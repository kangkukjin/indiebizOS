/**
 * Electron Preload 스크립트
 * 렌더러 프로세스에서 안전하게 사용할 수 있는 API 노출
 */

const { contextBridge, ipcRenderer, clipboard, webUtils } = require('electron');

// 렌더러 프로세스에 노출할 API
contextBridge.exposeInMainWorld('electron', {
  getUILocale: () => ipcRenderer.invoke('ui-locale:get'),
  setUILocale: locale => ipcRenderer.invoke('ui-locale:set', locale),
  onUILocale: callback => {
    const listener = (_, locale) => callback(locale);
    ipcRenderer.on('ui-locale:changed', listener);
    return () => ipcRenderer.removeListener('ui-locale:changed', listener);
  },
  // 클립보드 기능
  // ★주의: 아래 두 직접 호출은 샌드박스 렌더러(Electron 20+ 기본)에선 clipboard 가
  // undefined 라 호출 시 throw. IPC 판(readClipboardText)이 확실한 경로다.
  copyToClipboard: (text) => clipboard.writeText(text),
  readFromClipboard: () => clipboard.readText(),
  readClipboardText: () => ipcRenderer.invoke('read-clipboard-text'),

  // API 포트 가져오기
  getApiPort: () => ipcRenderer.invoke('get-api-port'),

  // 외부 URL 열기
  openExternal: (url) => ipcRenderer.invoke('open-external', url),
  openRemoteDesktop: (device, route) => ipcRenderer.invoke('remote-desktop:open', device, route),
  // 미디어 세션(통화·확장 장치 카메라/마이크/스피커) 창 — 세션당 창 하나 (media-call.js)
  openMediaCall: (sessionId) => ipcRenderer.invoke('media-call:open', sessionId),

  // 메시지 등의 URL 을 런처의 인앱 브라우저(포식 브라우저)로 열기 — 창을 넘어 런처로 전달
  openInLauncherBrowser: (url) => ipcRenderer.invoke('open-in-launcher-browser', url),
  onOpenForageUrl: (callback) => {
    ipcRenderer.on('open-forage-url', (_, url) => callback(url));
  },
  removeOpenForageUrl: () => {
    ipcRenderer.removeAllListeners('open-forage-url');
  },

  // 웹뷰(포식 브라우저) 링크 우클릭 → "내 창고에 리트윗" 신호 (main.js guest context-menu 발신)
  onForageRetweetLink: (callback) => {
    ipcRenderer.on('forage-retweet-link', (_, info) => callback(info));
  },
  removeForageRetweetLink: () => {
    ipcRenderer.removeAllListeners('forage-retweet-link');
  },

  // 내장 alert/confirm 의 메인프로세스 판 — 윈도우 포커스 유실 버그(electron#19977) 우회.
  // src/main.tsx 부트스트랩이 window.alert/confirm 을 이걸로 갈아끼운다.
  // ★dialogPing 핸드셰이크가 먼저다: sendSync 는 메인에 리스너가 없으면 영원히 블록한다 —
  //   개발 모드에서 메인(기동 시 로드)이 옛 코드인 채 렌더러만 리로드되면 정확히 그 상태가
  //   된다(2026-08-31 실측: 런처 전체 먹통). invoke 는 리스너가 없으면 reject 라 안전한 탐침.
  dialogPing: () => ipcRenderer.invoke('native-dialog-ping'),
  dialogAlert: (message) => ipcRenderer.sendSync('native-dialog', 'alert', message),
  dialogConfirm: (message) => ipcRenderer.sendSync('native-dialog', 'confirm', message),

  // 앱 정보
  getAppInfo: () => ipcRenderer.invoke('get-app-info'),

  // 프로젝트 창 열기
  openProjectWindow: (projectId, projectName) =>
    ipcRenderer.invoke('open-project-window', projectId, projectName),

  // 폴더 창 열기
  openFolderWindow: (folderId, folderName) =>
    ipcRenderer.invoke('open-folder-window', folderId, folderName),

  // 커뮤니티 창 열기 (옛 IndieNet — IBL 커뮤니티 계기를 전용 창으로)
  openCommunityWindow: () =>
    ipcRenderer.invoke('open-community-window'),

  // 메신저 창 열기 (옛 이웃관리·빠른 연락처 — IBL 메신저 계기를 전용 창으로)
  openMessengerWindow: () =>
    ipcRenderer.invoke('open-messenger-window'),

  // 시스템 AI 창 열기
  openSystemAIWindow: () =>
    ipcRenderer.invoke('open-system-ai-window'),

  // 다중채팅방 창 열기
  openMultiChatWindow: (roomId, roomName) =>
    ipcRenderer.invoke('open-multichat-window', roomId, roomName),

  // 프로젝트 보조 패널 창 열기 (panel: 'teamchat' | 'switches')
  openProjectPanelWindow: (panel, projectId, projectName) =>
    ipcRenderer.invoke('open-project-panel-window', panel, projectId, projectName),

  // PC Manager 창 열기
  openPCManagerWindow: (initialPath) =>
    ipcRenderer.invoke('open-pcmanager-window', initialPath),

  // Photo Manager 창 열기
  openPhotoManagerWindow: (initialPath) =>
    ipcRenderer.invoke('open-photo-manager-window', initialPath),

  // 안경 메뉴 도구 창 열기 (prompt-composition | guides | vocabulary)
  openToolWindow: (kind, folderId) =>
    ipcRenderer.invoke('open-tool-window', kind, folderId),
  notifyVocabularyChanged: () => ipcRenderer.send('vocabulary-changed'),
  onVocabularyChanged: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('vocabulary-changed', listener);
    return () => ipcRenderer.removeListener('vocabulary-changed', listener);
  },

  // 강의 만들기 워크스페이스 창 열기
  openLectureWorkspaceWindow: (lectureId) =>
    ipcRenderer.invoke('open-lecture-workspace-window', lectureId),

  // 강의 워크스페이스: 다른 강의 선택 신호 수신
  onLectureWorkspaceSelect: (callback) => {
    ipcRenderer.on('lecture-workspace-select', (_, lectureId) => callback(lectureId));
  },
  removeLectureWorkspaceSelectListener: () => {
    ipcRenderer.removeAllListeners('lecture-workspace-select');
  },

  // 런처 새로고침 요청
  refreshLauncher: () => ipcRenderer.invoke('refresh-launcher'),
  onQuestionInbox: (callback) => {
    const open = () => callback();
    ipcRenderer.on('open-question-inbox', open);
    return () => ipcRenderer.removeListener('open-question-inbox', open);
  },
  onLauncherRefresh: (callback) => {
    ipcRenderer.on('refresh-launcher', () => callback());
  },
  removeLauncherRefresh: () => {
    ipcRenderer.removeAllListeners('refresh-launcher');
  },

  // 폴더에서 아이템을 런처로 드롭
  dropItemToLauncher: (itemId, itemType, sourceFolderId) =>
    ipcRenderer.invoke('drop-item-to-launcher', itemId, itemType, sourceFolderId),

  // 폴더에서 다른 폴더로 아이템 드롭
  dropItemToFolder: (itemId, itemType, targetFolderId, sourceFolderId) =>
    ipcRenderer.invoke('drop-item-to-folder', itemId, itemType, targetFolderId, sourceFolderId),

  // 열려있는 폴더 창 목록
  getOpenFolderWindows: () =>
    ipcRenderer.invoke('get-open-folder-windows'),

  // 런처 창 위치 정보
  getLauncherBounds: () =>
    ipcRenderer.invoke('get-launcher-bounds'),

  // 폴더에서 아이템 드롭 이벤트 수신 (런처용)
  onItemDroppedFromFolder: (callback) => {
    ipcRenderer.on('item-dropped-from-folder', (_, data) => callback(data));
  },

  // 아이템이 이 폴더로 드롭됨 이벤트 수신 (폴더용)
  onItemDroppedIntoFolder: (callback) => {
    ipcRenderer.on('item-dropped-into-folder', (_, data) => callback(data));
  },

  // 이벤트 리스너 제거
  removeItemDroppedFromFolder: () => {
    ipcRenderer.removeAllListeners('item-dropped-from-folder');
  },
  removeItemDroppedIntoFolder: () => {
    ipcRenderer.removeAllListeners('item-dropped-into-folder');
  },

  // 플랫폼 정보
  platform: process.platform,

  // 폴더 선택 다이얼로그
  selectFolder: () => ipcRenderer.invoke('select-folder'),

  // 파일 하나 선택 다이얼로그 — { title, defaultPath }
  selectFile: (opts) => ipcRenderer.invoke('select-file', opts),

  // 이미지 파일 선택 다이얼로그 (다중 선택)
  selectImages: () => ipcRenderer.invoke('select-images'),

  // 임의 파일 선택 다이얼로그 (다중 선택, 확장자 무필터 — 공유창고 넣기)
  selectFiles: () => ipcRenderer.invoke('select-files'),

  // OS 드래그앤드롭 File 객체 → 절대경로 (Electron 32+ 에서 File.path 제거된 정식 대체)
  getPathForFile: (file) => webUtils.getPathForFile(file),

  // 파일 드래그 아웃(창 밖 파인더·바탕화면으로 끌어 저장) — dragstart 에서 preventDefault
  // 후 호출하면 메인이 네이티브 OS 드래그로 전환한다. path=로컬 파일이면 즉시,
  // url=원격/폰 파일이면 (포식 세션 쿠키로) 받아서. cancel=받는 중 버튼 놓음.
  dragOutFile: (payload) => ipcRenderer.send('drag-out-file', payload),
  dragOutCancel: () => ipcRenderer.send('drag-out-cancel'),

  // === 포식 브라우저 비밀번호 금고 (크롬 비번 채우기) ===
  foragePwListHost: (url) => ipcRenderer.invoke('forage-pw-list-host', url),
  foragePwFill: (contentsId, username) => ipcRenderer.invoke('forage-pw-fill', contentsId, username),
  embeddedBrowserUI: (action, id, contentsId) => ipcRenderer.invoke('embedded-browser-ui', action, id, contentsId),
  onEmbeddedBrowserChanged: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('embedded-browser-changed', listener);
    return () => ipcRenderer.removeListener('embedded-browser-changed', listener);
  },
  foragePwSave: (origin, username, password) =>
    ipcRenderer.invoke('forage-pw-save', origin, username, password),
  foragePwRemove: (origin, username) =>
    ipcRenderer.invoke('forage-pw-remove', origin, username),
  foragePwListAll: () => ipcRenderer.invoke('forage-pw-list-all'),
  foragePwImportChrome: () => ipcRenderer.invoke('forage-pw-import-chrome'),

  // === 에이전트 선택 IPC (스케줄 결과 전달용) ===
  onSelectAgent: (callback) => {
    ipcRenderer.on('select-agent', (_, agentName) => callback(agentName));
  },
  removeSelectAgentListener: () => {
    ipcRenderer.removeAllListeners('select-agent');
  }
});
