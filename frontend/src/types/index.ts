/**
 * IndieBiz 타입 정의
 */

// 아웃오브프로세스 CLI 프로바이더 — 자체 인증(구독 로그인)이라 API 키 칸이 필요 없다.
// 디스크에 세션을 남기고, 그 세션은 대화 세션마다 따로다(대화창의 '새 세션'이 CLI 세션도 새로 연다).
// ★UI 가 이 성질을 물을 때는 프로바이더 이름을 직접 비교하지 말고 isCliProvider 를 쓸 것 —
//   백엔드 정본은 providers/cli_provider.py 의 CliSubprocessProvider 다.
export const CLI_PROVIDERS = ['claude_code', 'codex'] as const;

export function isCliProvider(provider?: string | null): boolean {
  return !!provider && (CLI_PROVIDERS as readonly string[]).includes(provider);
}

// 이 컴퓨터에서 도는 모델. 이름을 직접 적지 않고 등록부 목록(LocalModelPicker)에서 고르며 API 키가 없다.
export const LOCAL_PROVIDER = 'local';

// 모델 칸의 예시 문구. CLI 프로바이더는 full 모델 ID 가 아니라 **그 CLI 의 모델 선택자**를
// 받는다 — claude_code 는 별칭(`opus`), codex 는 계열 별칭 또는 슬러그(+선택적 `:추론강도`).
// ★모델 목록을 여기 나열하지 않는다(은퇴하면 낡는다) — 예시 하나만, 그것도 버전 없는 별칭으로 둔다.
export function modelPlaceholder(provider?: string | null, fallback = ''): string {
  if (provider === 'exaone') return 'k-exaone_v2.5';
  if (provider === 'codex') return 'astra:high';
  if (provider === 'claude_code') return 'opus';
  return fallback;
}

// 모델 칸 아래 보조 설명. 칸 하나가 두 축을 싣는 경우처럼, 적는 법을 모르면
// 쓸 수 없는 프로바이더에만 뜬다(빈 문자열이면 표시하지 않는다).
export function modelFieldHint(provider?: string | null): string {
  if (provider === 'codex') {
    return '버전 없는 계열 이름(`astra` · `sol` 등)을 적으면 새 모델이 나올 때 자동으로 따라가고, '
      + '전체 이름(`gpt-6-astra`)을 적으면 그 판에 고정됩니다. '
      + '모델 뒤에 `:추론강도` 를 붙여 강도까지 지정합니다 — low · medium · high · xhigh · max · ultra '
      + '(모델마다 지원 범위가 다릅니다). 생략하면 Codex 앱의 설정을 따릅니다.';
  }
  if (provider === 'claude_code') {
    return 'Claude Code 의 모델 별칭을 씁니다 — opus · sonnet · haiku (또는 전체 모델 ID).';
  }
  return '';
}

// 프로젝트
export interface Project {
  id: string;
  name: string;
  type: 'project' | 'folder';
  project_kind?: 'general' | 'research';
  project_uid?: string;
  path?: string;
  created_at: string;
  icon_position: [number, number];
  parent_folder: string | null;
  last_opened: string | null;
  items?: string[]; // 폴더인 경우
  in_trash?: boolean; // 휴지통 여부
}

// 앱모드 홈 레이아웃 — 자유배치·폴더·앱저장소 개인화 레이어 (data/launcher_app_layout.json)
export interface AppFolder {
  label: string;
  icon: string;
}
export interface AppLayout {
  version: number;
  positions: Record<string, [number, number]>; // appId|folderId → 홈 좌표
  folders: Record<string, AppFolder>;           // folderId → 폴더 메타
  membership: Record<string, string>;           // appId → folderId 소속
  removed: string[];                             // 앱저장소로 내려간 appId(홈에서 뺌, 복구 가능)
  uninstalled?: string[];                        // 완전 삭제된 appId(카탈로그에서 영구 제거)
  promoted?: string[];                           // 런처 모드 선택기에 올린 appId(순서 = 바 표시 순서)
}

// 스위치
export interface Switch {
  id: string;
  name: string;
  type: 'switch';
  icon: string;
  description: string;
  command: string;
  created: string;
  last_run: string | null;
  run_count: number;
  icon_position: [number, number];
  parent_folder: string | null;
  in_trash: boolean;
  config: Record<string, unknown>;
}

// 에이전트
export interface Agent {
  id: string;
  name: string;
  type: 'internal' | 'external';
  email?: string;
  active: boolean;
  ai: {
    provider: 'anthropic' | 'openai' | 'google' | 'openrouter' | 'deepseek' | 'exaone' | 'claude_code' | 'codex' | 'ollama' | 'local';
    api_key?: string;
    model: string;
  };
  // 실행 상태 — 백엔드 등기부(agent_runners)가 진실. GET /agents 가 부착 (2026-08-10).
  running?: boolean;
  // 표시용 — 기어가 해소한 실효 모델(per-agent 모델 폐지 후 ai 대신 이걸 표시). 백엔드 GET /agents 가 부착.
  effective_model?: {
    provider?: string;
    model?: string;
    tier?: string;
    source?: string;
  };
  allowed_tools?: string[];   // deprecated (하위 호환)
  allowed_nodes?: string[];   // Phase 16: IBL 노드 기반
  ibl_only?: boolean;
  channels?: Channel[];
  // 단일 채널 형식 (기존 호환)
  channel?: 'gmail' | 'nostr' | null;
  gmail?: GmailConfig;
  nostr?: NostrConfig;
  // 역할 (개별 프롬프트)
  role?: string;
  // 자동 프롬프트용 역할 설명
  role_description?: string;
}

// Gmail 채널 설정
export interface GmailConfig {
  client_id: string;
  client_secret: string;
  token_file?: string;
}

// Nostr 채널 설정
export interface NostrConfig {
  key_name: string;
  private_key?: string;
  relays: string[];
}

// 채널
export interface Channel {
  type: 'gmail' | 'nostr';
  email?: string;
  client_id?: string;
  client_secret?: string;
  token_file?: string;
  key_name?: string;
  private_key?: string;
  relays?: string[];
}

// 도구 (확장)
export interface ToolInfo {
  name: string;
  description: string;
  uses_ai?: boolean;
  is_base_tool?: boolean;
}

// 메시지
export interface Message {
  id: number;
  from_agent_id: number;
  to_agent_id: number;
  content: string;
  timestamp: string;
}

// 도구
export interface Tool {
  name: string;
  description: string;
  uses_ai?: boolean;
  ai_config_key?: string;
  is_base_tool?: boolean;
}

// 통합 이벤트 (캘린더 + 스케줄러)
export interface SchedulerTask {
  paused?: boolean;
  missing_actions?: string[];
  missing_project?: string;
  id: string;
  title?: string;        // 통합 이벤트 제목
  name?: string;         // 하위 호환 (title과 동일)
  description?: string;
  time?: string;         // HH:MM format
  date?: string;         // YYYY-MM-DD
  type?: string;         // anniversary, birthday, appointment, reminder, schedule, other
  enabled?: boolean;
  action?: string;       // null이면 순수 캘린더, 있으면 실행 가능
  last_run?: string | null;
  repeat?: string;       // none, daily, weekly, monthly, yearly, interval
  weekdays?: number[];   // 0=월 ~ 6=일 (weekly용)
  month?: number;        // 1-12 (yearly용)
  day?: number;          // 1-31 (yearly용)
  interval_hours?: number;  // 시간 간격 (interval용)
  action_params?: Record<string, any>;
  created_at?: string;
}

// 스케줄러 작업 종류
export interface SchedulerAction {
  id: string;
  name: string;
}

// 데스크탑 아이템 (프로젝트, 폴더, 스위치 통합)
export type DesktopItem = Project | Switch;

// 앱 뷰
export type AppView = 'launcher' | 'manager' | 'chat';

// 창 위치 정보
export interface WindowBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

// 열린 폴더 창 정보
export interface OpenFolderInfo {
  folderId: string;
  bounds: WindowBounds;
}

// 드롭된 아이템 정보
export interface ItemDroppedData {
  itemId: string;
  itemType: string;
  sourceFolderId: string;
}

// Electron API
export interface ElectronAPI {
  getApiPort: () => Promise<number>;
  openExternal: (url: string) => Promise<void>;
  openRemoteDesktop?: (device: string, route: 'auto' | 'tunnel') => Promise<{ route: 'direct' | 'tunnel' | 'helper' }>;
  // 미디어 세션 창(통화·확장 장치 카메라/마이크/스피커) — 세션당 하나, media-call.js
  openMediaCall?: (sessionId: string) => Promise<{ opened: boolean }>;
  // 메시지 등의 URL 을 런처의 인앱 브라우저(포식 브라우저) 탭으로 열기
  openInLauncherBrowser?: (url: string) => Promise<void>;
  onOpenForageUrl?: (callback: (url: string) => void) => void;
  removeOpenForageUrl?: () => void;
  // preload.js 의 clipboard 브리지. ★동기 두 개는 샌드박스 렌더러에선 호출 시 throw —
  // IPC 판(readClipboardText)이 확실한 경로.
  copyToClipboard: (text: string) => void;
  readFromClipboard: () => string;
  readClipboardText?: () => Promise<string>;
  getAppInfo: () => Promise<{
    version: string;
    name: string;
    isDev: boolean;
  }>;
  openProjectWindow: (projectId: string, projectName: string) => Promise<void>;
  openFolderWindow: (folderId: string, folderName: string) => Promise<void>;
  openCommunityWindow: () => Promise<void>;
  openMessengerWindow: () => Promise<void>;
  openSystemAIWindow: () => Promise<void>;
  openMultiChatWindow: (roomId: string, roomName: string) => Promise<void>;
  openProjectPanelWindow?: (panel: 'teamchat' | 'switches', projectId: string, projectName: string) => Promise<void>;
  openPCManagerWindow: (initialPath?: string | null) => Promise<void>;
  openPhotoManagerWindow: (initialPath?: string | null) => Promise<void>;
  openLectureWorkspaceWindow: (lectureId?: string | null) => Promise<void>;
  openToolWindow?: (kind: 'prompt-composition' | 'guides' | 'vocabulary' | 'external-users' | 'member-pcs' | 'coding' | 'documents' | 'spreadsheets' | 'grimoire', folderId?: string) => Promise<boolean | void>;  // true=창 열림. 옛 메인(undefined)·모르는 kind(false)면 호출자가 물러선다
  notifyVocabularyChanged?: () => void;
  onVocabularyChanged?: (callback: () => void) => () => void;
  onLectureWorkspaceSelect?: (callback: (lectureId: string) => void) => void;
  removeLectureWorkspaceSelectListener?: () => void;
  openPath: (path: string) => Promise<void>;

  // 런처 새로고침
  refreshLauncher: () => Promise<boolean>;
  onQuestionInbox?: (callback: () => void) => () => void;
  onLauncherRefresh: (callback: () => void) => void;
  removeLauncherRefresh: () => void;

  // 창 간 드래그 드롭 API
  dropItemToLauncher: (itemId: string, itemType: string, sourceFolderId: string) => Promise<boolean>;
  dropItemToFolder: (itemId: string, itemType: string, targetFolderId: string, sourceFolderId: string) => Promise<boolean>;
  getOpenFolderWindows: () => Promise<OpenFolderInfo[]>;
  getLauncherBounds: () => Promise<WindowBounds | null>;

  // 이벤트 리스너
  onItemDroppedFromFolder: (callback: (data: ItemDroppedData) => void) => void;
  onItemDroppedIntoFolder: (callback: (data: ItemDroppedData) => void) => void;
  removeItemDroppedFromFolder: () => void;
  removeItemDroppedIntoFolder: () => void;

  platform: string;

  // 폴더 선택 다이얼로그
  selectFolder: () => Promise<string | null>;

  // 이미지 파일 선택 다이얼로그 (다중 선택)
  selectImages: () => Promise<string[] | null>;

  // 임의 파일·폴더 선택 다이얼로그 (다중 선택, 확장자 무필터) — 공유창고 넣기·form 의 files 필드
  selectFiles: () => Promise<string[] | null>;

  // 파일 하나 선택 다이얼로그(시작 폴더 지정) — 계기 입력의 browse(문서 앱 "열기")
  selectFile?: (opts?: { title?: string; defaultPath?: string }) => Promise<string | null>;

  // OS 드래그앤드롭 File 객체 → 절대경로 (Electron 32+ 에서 File.path 제거된 정식 대체)
  getPathForFile?: (file: File) => string;

  // 파일을 창 밖(파인더·바탕화면)으로 끌어 저장 — path/paths=로컬 원본 즉시, url=받아서.
  dragOutFile?: (payload: {
    url?: string; path?: string; paths?: string[]; name?: string; mtime?: string;
  }) => void;
  dragOutCancel?: () => void;
}

declare global {
  interface Window {
    electron?: ElectronAPI;
  }
}
