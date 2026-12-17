import type { ChatMessage, ToolActivity, TodoItem, QuestionItem, PlanModeState } from './types';

/** 저장/전송 방식만 교체한다. 입력·첨부·표시·복사·도구 패널은 ChatView가 소유한다. */
export interface ChatSession {
  title?: string;
  /** 실행자 CLI 세션의 크기 — 마지막 라운드의 문맥 토큰. CLI 세션이 없으면(API 공급자·새 세션) 비어 있다. */
  contextTokens?: number;
  origin?: string;
  statusNote?: string;
  waiting?: {request_id:string;position:number;state:string}[];
  dropPending?: (requestId:string)=>Promise<void>;
  messages: ChatMessage[];
  loading: boolean;
  canSteer?: boolean;
  streamingContent?: string;
  toolHistory?: ToolActivity[];
  thinkingText?: string;
  todos?: TodoItem[];
  questions?: QuestionItem[];
  asyncQuestionId?: string;
  planMode?: PlanModeState;
  error?: string;
  hasOlder?: boolean;
  loadOlder: () => Promise<void>;
  send: (text: string, files: File[], actionHint: string | null) => Promise<boolean>;
  cancel: () => Promise<void>;
  respondToPanel?: (action: 'answer' | 'approve' | 'reject', message: string) => Promise<boolean>;
}
