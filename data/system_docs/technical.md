---
title: 기술 참조
scope: API 엔드포인트, 설정 파일 위치, AI 프로바이더, 프롬프트 XML 구조, 감각 전처리
owner_code: api_*.py, providers/, ibl_engine.py
last_updated: 2026-12-25
see_also: [architecture.md, ibl.md]
---

# IndieBiz OS 기술 문서

## API 엔드포인트

### 프로젝트 관리
- `GET /projects` - 프로젝트 목록 조회
- `POST /projects` - 프로젝트 생성
- `DELETE /projects/{project_id}` - 프로젝트 삭제
- `PUT /projects/{project_id}/position` - 프로젝트 위치 업데이트
- `POST /projects/{project_id}/trash` - 휴지통으로 이동
- `PUT /projects/{project_id}/rename` - 이름 변경
- `POST /projects/{project_id}/copy` - 프로젝트 복사
- `GET /projects/{project_id}/config` - 프로젝트 설정 조회
- `PUT /projects/{project_id}/config` - 프로젝트 설정 업데이트

### 에이전트 관리
- `GET /projects/{project_id}/agents` - 에이전트 목록
- `POST /projects/{project_id}/agents` - 에이전트 생성
- `PUT /projects/{project_id}/agents/{agent_id}` - 에이전트 업데이트
- `DELETE /projects/{project_id}/agents/{agent_id}` - 에이전트 삭제
- `POST /projects/{project_id}/agents/{agent_id}/start` - 에이전트 시작
- `POST /projects/{project_id}/agents/{agent_id}/stop` - 에이전트 중지
- `POST /projects/{project_id}/agents/{agent_id}/command` - 명령 전송. `background:true` 면 접수증(`task_id`·`state`·`status_url`)을 즉시 돌려준다(2026-10-05, 작업 선발급). 리허설 명령(`origin:"training"`)은 `/system-ai/chat`과 같은 `session` 손잡이를 받는다(2026-11-27): `"new"` = 새 예행 대화, id = 그 대화를 잇기, 응답에 `session_id`. 새 예행 대화의 문답만 그 세션에 묶이고 기존 예행 이력(세션 없이 쌓인 문답)과 서로 보이지 않는다. 끝난 예행 대화의 글(메시지·작업·턴 이벤트)은 프로젝트 `conversations.db`에 두지 않고 `data/rehearsal_store/<프로젝트>.db`로 옮긴다(2026-11-30, `rehearsal_store`). 에이전트가 대화 DB를 셸이나 `[sense:sqlite]`로 직접 읽을 때 예행의 답이 지난 대화로 섞이지 않게 하려는 것이다. 예행 이력·예행 목록·끝난 예행 작업의 접수증은 보관소에서 읽고, 세션과 턴의 뼈대는 본체에 남아 예행 대화를 이을 수 있다. 예행의 결과를 받을 때는 `tasks` 표를 직접 읽지 말고 접수증의 `status_url`을 쓴다.
- `GET /projects/{project_id}/agents/{agent_id}/tasks/{task_id}` - 접수한 작업의 상태·결과 조회(`?wait=`초 제한 대기, 상한 30). 경로의 agent 는 저장된 `delegated_to` 와 대조. 상태 투영=`delegation_tasks.task_view`
- `GET /projects/{project_id}/agents/{agent_id}/role` - 역할 조회
- `PUT /projects/{project_id}/agents/{agent_id}/role` - 역할 업데이트
- `PUT /projects/{project_id}/agents/role-descriptions` - 역할 설명 일괄 업데이트
- `GET /projects/{project_id}/agents/{agent_id}/note` - 메모 조회
- `PUT /projects/{project_id}/agents/{agent_id}/note` - 메모 저장

### 스위치 관리
- `GET /switches` - 스위치 목록
- `POST /switches` - 스위치 생성
- `DELETE /switches/{switch_id}` - 스위치 삭제
- `POST /switches/{switch_id}/execute` - 스위치 실행
- `PUT /switches/{switch_id}/position` - 위치 업데이트

### 시스템 AI
- `GET /system-ai` - 시스템 AI 설정 조회
- `PUT /system-ai` - 시스템 AI 설정 업데이트
- `POST /system-ai/chat` - 시스템 AI와 대화. 본문 `origin:"training"` = 리허설 턴(에피소드·궤적 source `training`, 대화는 `rehearsal` 스레드, CLI 세션 `…@rehearsal`, 증류 없음, 주인이 시킨 턴이 아니므로 봉인 세대의 원천은 제안만). 다른 값은 400. 리허설 턴은 본문 `session`으로 예행 대화를 고른다(2026-11-26): 생략 = 기존 예행 대화, `"new"` = 새 예행 대화(앞선 예행 문답도 CLI 세션도 물려받지 않는다 — 서로 독립이어야 하는 시험 과제마다), 그 밖 = 응답의 `session_id`로 받은 예행 대화를 잇는다(없으면 404). 리허설이 아닌 요청에 실으면 400(실제 대화의 세션은 `/chat-sessions`). 응답에 `task_id`·`status_url`(2026-10-05); `background:true` 면 접수증(`state:"queued"`)만 즉시 반환하고 예외는 작업을 `failed` 로 남긴다
- `GET /system-ai/tasks/{task_id}` - 접수한 작업의 상태·결과 조회(`?wait=`초 제한 대기, 상한 30). 종료 상태에서만 `result` 전문(실패면 `error`). 완료 상태와 업무 달성 판정은 별개
- `GET /system-ai/prompts/config` - 프롬프트 설정 조회
- `PUT /system-ai/prompts/config` - 프롬프트 설정 업데이트 (역할 프롬프트 토글)
- `GET /system-ai/prompts/role` - 역할 프롬프트 조회
- `PUT /system-ai/prompts/role` - 역할 프롬프트 업데이트
- `GET /prompt-composition/agents` · `POST /prompt-composition/assemble` - **프롬프트 구성** 표면(런처 안경 메뉴). 에이전트 종류(시스템 AI·프로젝트 에이전트·포식/앱메이커 변형·의식·의식 감독·무의식·최종 평가자·심층기억·이력 압축·가이드 순찰·IBL 번역·자동응답)마다 프롬프트 조각을 순서·출처·조건·분량과 함께 돌려준다. 연상기억 같은 가변 조각은 샘플 메시지 한 건으로 실제 조립(LLM 0). 정본=`backend/cognition/prompt_composition.py`, 로컬 전용(프롬프트·기억 본문 노출)
- `GET /guides` · `GET /guides/{name}` · `PUT /guides/{name}` - **가이드 파일** 표면(런처 안경 메뉴). `data/guides/*.md` 전체를 등록(guide_db.json)·신선도(guide_registry: 작성·최종수정·무수정 사용·마지막 검토)·예산(lifecycle_policy)·정리 후보 표식과 함께 목록으로 주고, 본문 읽기·저장(기존 파일만, 예산 초과는 알림). 정본=`backend/datastore/guide_registry.guide_catalog`, 로컬 전용. 프롬프트 구성·가이드 파일·내 어휘 셋은 Electron 에서 독립 OS 창(`frontend/electron/windows.js` `createToolWindow(kind)` — kind 별 싱글턴, 내 어휘만 폴더별 키), 웹 표면은 해시 라우트 `#/prompt-composition`·`#/guides`·`#/vocabulary`(`ab0ed494`). **IBL 사전**(마법책)도 같은 `createToolWindow('grimoire')` 독립 창(`#/grimoire`, 안경 메뉴엔 없고 대화창 헤더의 사전 단추가 연다). 고른 낱말은 localStorage `indiebiz_grimoire_select` + `storage` 이벤트로 그 사전을 마지막으로 연 대화창(`indiebiz_grimoire_owner` 표)의 입력 칩에 돌아간다(`frontend/src/components/chat/grimoire-relay.ts`). 네이티브 창이 못 열리면(웹 표면·재시작 전 옛 메인) 대화창 위 모달로 물러선다
- `GET /system-ai/status` - 준비 판정. `ready` 는 provider 를 본다(무키 프로바이더 claude_code·codex·ollama 는 키 없이 ready — `provider_needs_api_key` 정본, 2026-09-02 수리)
- `GET /system-ai/candidates` - 이 기계가 이미 가진 AI 후보 `{items:[{provider, model, source, kind, login?}]}` — 환경변수 키 · 설치된 CLI · 로컬 모델 서버 (`backend/base/ai_candidates.py`, 카탈로그=`data/ai_provider_catalog.yaml`)
- `POST /system-ai/probe` - `{provider, model, api_key?}` 실응답 1턴 검증. 실패는 원인별 kind(no_key/auth/model/cli_login/local_down/timeout…). 저장 안 함 — 검증 → 저장 순서 (첫 성공 온보딩, `api_onboarding.py`, 로컬 전용)
- `GET /system-ai/onboarding` · `POST /system-ai/onboarding/dismiss` - 온보딩 상태(`data/onboarding_state.json`, first_reply_at = `save_conversation("assistant")` 첫 기록)

### 도구 패키지 관리
- `GET /packages` - 전체 패키지 목록
- `GET /packages/installed` — 이 몸에 있는 묶음(잠든 묶음 포함, 활성 여부는 `active`).
- `GET /packages/available` — 보유 묶음과 선반 원본(`location: "shelf"`).
- `GET /packages/{package_id}` - 패키지 상세 정보
- `POST /packages/{package_id}/install` — 선반 부품 설치. 이미 보유하면 `already_owned`를 반환한다.
- `GET /packages/{package_id}/impact` — 제거 전 영향 조회.
- `POST /packages/{package_id}/uninstall` — 들인 부품 제거. 함께 제거할 부품까지 확인했으면 `{"cascade": true}`로 요청한다. `DELETE /packages/{package_id}/remove`는 연쇄 제거 없이 같은 제거 절차를 호출한다.
- `GET /install-approvals` · `POST /install-approvals/approve|reject` - `[self:install_lib]` 공급망 방어 게이트의 **사람 전용 승인 채널**(조종실 도구 관리 창 '라이브러리 설치 승인' 판이 부른다, 2026-09-06). AI 는 `check:true`(부작용 0)로 있는지 보고, 없으면 `{package, reason}` 으로 대기열 등록+알림만 — 자동 설치는 없다(사용자 판정). 이미 깔린 배포판은 승인 없이 installed 즉답. 어떤 도구가 세상에 있는지는 **세상의 도구 지도** `data/guides/world_tools.md`(guide_db 등록, 12_ibl_only Key Principles 2 가 입구) — AI 가 쓰고 사람이 고치는 목차. 가드 `test_world_tools_install_gate_2026_09_06`.
- `POST /packages/analyze-folder` - 폴더 분석
- `POST /packages/analyze-folder-ai` - AI 폴더 분석
- `POST /packages/register` - 외부 도구 등록
- **내 어휘** — `GET /vocabulary`는 보유 묶음과 선반 항목, 활성·준비 상태, 원장 판본(`revision`)을 반환한다. `POST /vocabulary/{package_id}/activation`은 사람의 요청을 확인하고 `active` 값에 따라 보유 묶음을 깨우거나 잠재운다. 필수 묶음은 활성 상태를 유지한다. `GET /vocabulary/{package_id}/words`는 낱말, `GET|POST /vocabulary/desktop`은 아이콘 배치를 다룬다. `GET /vocabulary/{package_id}/export`로 묶음을 내보내고 `POST /vocabulary/import`로 들인 파일은 잠든 상태로 시작한다. [부품 관리](packages.md#기본판과-몸에-들인-부품) · [파일 형식](../../docs/IBLPACK_FORMAT.md)

### 도구 관리
- `GET /tools` - 활성 도구 목록
- `GET /tool-settings` - 도구 AI 설정 조회
- `GET /tool-settings/{tool_key}` - 특정 도구 설정
- `PUT /tool-settings/{tool_key}` - 도구 설정 업데이트
- `POST /projects/{project_id}/auto-assign-tools` - 도구 자동 배분

### 프롬프트 생성
- `POST /projects/{project_id}/generate-prompts` - 프롬프트 생성
- `POST /projects/{project_id}/save-prompts` - 프롬프트 저장

### 스케줄러
- `GET /scheduler/tasks` - 예약 작업 목록
- `POST /scheduler/tasks` - 예약 작업 생성
- `PUT /scheduler/tasks/{task_id}` - 예약 작업 수정
- `DELETE /scheduler/tasks/{task_id}` - 예약 작업 삭제
- `POST /scheduler/tasks/{task_id}/toggle` - 활성화/비활성화
- `POST /scheduler/tasks/{task_id}/run` - 즉시 실행

### 휴지통
- `GET /trash` - 휴지통 목록
- `POST /trash/{item_id}/restore` - 복구
- `DELETE /trash` - 휴지통 비우기

### 비즈니스 관리 (/business)
- `GET /business` - 비즈니스 목록
- `POST /business` - 비즈니스 생성
- `PUT /business/{id}` - 비즈니스 수정
- `DELETE /business/{id}` - 비즈니스 삭제
- `GET /business/{id}/items` - 비즈니스 항목 목록
- `POST /business/{id}/items` - 비즈니스 항목 생성
- `PUT /business/items/{id}` - 비즈니스 항목 수정
- `DELETE /business/items/{id}` - 비즈니스 항목 삭제

### 이웃 관리 (/business/neighbors)
- `GET /business/neighbors` - 이웃 목록
- `POST /business/neighbors` - 이웃 생성
- `PUT /business/neighbors/{id}` - 이웃 수정
- `DELETE /business/neighbors/{id}` - 이웃 삭제 (소프트 삭제 — tombstone)
- `GET /business/neighbors/{id}/contacts` - 연락처 목록
- `POST /business/neighbors/{id}/contacts` - 연락처 추가
- `DELETE /business/contacts/{id}` - 연락처 삭제

### 폰↔PC 동기화 (/business/sync)
- `GET /business/sync/export` - business.db 동기화 스냅샷(삭제 tombstone 포함)
- `POST /business/sync/merge` - 다른 기기 export를 합집합 머지(LWW+tombstone) 후 최신 스냅샷 반환
- 주소록 메타데이터(이웃·연락처·사업·아이템·문서·지침)만 대상. 메시지/글 내용은 릴레이/Gmail 수렴이라 제외.
- 인증: `remote_access_guard`가 외부(터널) 요청에 launcher 세션 강제, localhost(데스크탑) 통과.
- 스냅샷 교환의 공통 골격(봉투/직접 페이로드 판별, merge→export 순서, `InvalidSyncPayload`)은 `backend/services/sync_exchange.py`(2026-09-11 `be8bf2b6`) — 도메인 LWW·tombstone·이미지 규칙은 `api_business`·`api_finance`·`api_health` 각자 소유.
- 트리거: `[fn:폰주소록동기화]` 또는 `[self:script]{id:"폰동기화"}`(맥 주도 USB adb) 또는 폰 `phone_api` 직접 호출.
- ※ IndieNet 전용 REST(`/indienet/*`)는 제거됨 — 커뮤니티/메신저는 IBL 계기(others:feed/board/messages/nostr)로만 접근.

### 메시지 관리 (/business/messages)
- `GET /business/messages` - 메시지 목록
- `POST /business/messages` - 메시지 생성
- `POST /business/messages/{id}/processed` - 처리 완료 표시
- `POST /business/messages/{id}/replied` - 응답 완료 표시

### 채널 설정 (/business/channels)
- `GET /business/channels` - 채널 설정 목록
- `GET /business/channels/{type}` - 특정 채널 설정
- `PUT /business/channels/{type}` - 채널 설정 수정
- `POST /business/channels/{type}/poll` - 즉시 폴링
- `GET /business/channels/poller/status` - 폴러 상태

### 자동응답 V3 (/business/auto-response)
Tool Use 기반 단일 AI 호출로 판단/검색/발송 통합

- `GET /business/auto-response/status` - 자동응답 상태
- `POST /business/auto-response/start` - 자동응답 시작
- `POST /business/auto-response/stop` - 자동응답 중지

### IBL 실행·번역 (/ibl) — api_ibl.py
- `POST /ibl/execute` — 문장 실행. `POST /ibl/translate`(자연어→IBL, 조종실) · `POST /ibl/validate`(dry-run: 부작용 미리보기 + `typecheck`{ok, issues, types, fn_returns} — 정적 통화 검사, 2026-09-05; `/ibl/execute` 의 `check: true` 도 같은 검사만 돌려준다) · `GET /ibl/actions/catalog` · `POST /ibl/read_guide` · `POST /ibl/recover`(표면 티켓 회수 — 아래)
- **요청 봉투 = 행위자 3칸 + 표면**(2026-08-21): `agent_id`(발신 신원 — 없으면 `system_ai`, 이 표면은 전부 소유자 게이트 뒤다) · `task_id`(위임 체인 — 아웃오브프로세스 재진입이 부모 태스크를 복원하는 통로) · `origin`(출처. `user`=사람의 직접 명령, 포털 경유는 `portal`. 없으면 무출처로 원장에 남는다) · `surface`(`web`=원격런처/포털/폰 WebView — "소리가 어디서 나야 하는가"의 판정 축. 데스크탑은 보내지 않는다) · `project_id`/`project_path`.
- **현행 실행 계약**: 요청은 `edition:2`를 명시한다. `success`·`executed`·`diagnostic`은 실행 상태, `value`는 업무 값, `value_wire`는 손실 없는 타입 전송이다. 모델 표시 사본에서 wire가 생략되면 `result_ref`의 저장 원문을 조회한다. 검사기는 표시 미리보기를 완전한 결과로 판정하지 않는다.
- **원문과 재개**: 실행 원장이 완료한 호출과 증거를 보존한다. 중단 후 `resume:{run_id}`와 검증된 같은 code·inputs로 이어 실행하며 완료한 외부 작업을 재실행하지 않는다. `[self:write]{spill:true}`는 도구의 명시적 파일 싱크다.
- **현재 문법 작성 검사**: 공통 컴파일러의 `issues/guards/functions/warnings/preflight`를 MCP·직결·HTTP·CLI가 공유한다.
  진단 `location`은 함수 원문별 좌표, `call_path`는 호출 경로다. 조종실은 기존 검사 API를 사용한다.
  Hypothesis는 `backend/requirements-dev.txt`의 개발 의존성이고 런타임 번들에 넣지 않는다.
  도입·구/신 진단 대응: `docs/IBL_AUTHORING_SUPPORT_IMPLEMENTATION_2026_09_24.md`.
- **실행 범위와 형 검사**: 각 프로그램의 명시 입력과 지역 변수는 현행 컴파일러가 검사한다. 호출 사이에 암묵 턴 변수를 이어 붙이지 않는다. 재개는 실행 원장의 검증된 기록을 사용한다.
- **원문 조회 계약**(2026-09-12 ep3632, `db1e14aa`·`310d7aad`): 큰 결과의 표시 참조 `result_ref` 는 실제 큰 필드 `paths`·`max_limit`·바로 쓸 `read_args` 를 싣고, `execute_ibl(code:"", read_result:…)` 조회 응답의 `next_read` 는 같은 ID·경로·페이지 크기에 다음 offset 을 보존한다(마지막 페이지 null, 옛 `next_offset` 유지). 문자 한도·스키마는 `backend/base/result_read_contract.py` 가 소유해 네이티브 도구와 FastMCP 가 같은 스키마를 내며, 기본·상한은 60,000자 — 응답이 `_display.max_chars` 로 페이지 예산을 선언해 액션당 16K 전송 접힘에 본문·`next_read` 가 잘리지 않는다. 파일 입구의 `~workspace/…` 는 `runtime_utils.expand_body_path` 로 해소한다(`self:struct` 의 `file`, 봉투의 `saved_to_file.file_path`). 정본 `docs/EPISODE3632_READ_CONTRACT_2026_09_12.md`.
- **공통 완료 대기**: API는 `BaseProvider._execute_tool_to_completion`, CLI는 공통 MCP에서 `tool_completion.await_completion`을 사용한다. 기본 총시간 마감은 없다. IBL 판본 2의 기본 시간 예산도 없으며 단계·행·깊이 예산, 명시적 시간 예산, 사용자 취소는 유지한다. MCP는 HTTP 연결이 끊기면 기존 티켓을 회수하며 재제출하지 않는다. 연속 통신 장애는 별도로 120초 후 미확인 결과와 티켓을 반환한다. 상세: [공통 완료 대기](../../docs/PROVIDER_NEUTRAL_COMPLETION_WAIT_2026_09_24.md).
  CLI 무출력 감시는 턴별 `completion_channel`의 살아 있는 대기자 lease를 확인한다. 신호와 출력이 모두 없을 때만 무응답으로 종료하며, 사용자 취소는 stdout과 독립적으로 확인하고 IBL 실행기의 협력적 취소에 전달한다. Codex는 MCP 직접 호출, Claude Code는 MCP 자동 백그라운드 전환 비활성화로 같은 계약을 지킨다.
  외부 CLI의 숫자형 통신 한도는 `common.completion_contract.MCP_CLIENT_TIMEOUT_S`가 소유한다(현재 JS 타이머 안전 범위 내 약 24.8일). 이 호환 한도와 명시적 `recover` 조회 상한 840초는 작업 수명과 분리된다. 기존 자동 생성 900000ms 설정은 이행하고 다른 명시적 사용자 설정은 보존한다.
  티켓은 실행 소유 프로세스의 PID·생성 시각을 기록한다. 소유자 소실은 `interrupted`로 반환하고, 살아 있는 작업 티켓은 24h 스필 GC에서 제외한다. 완주 영수증의 기존 보관 기간과 명시적 백그라운드 상태 조회 계약은 유지한다. 프로세스가 죽은 작업을 자동 재실행하거나 복구 완료로 표현하지 않는다.
- **진행 신고 규약**: `ibl_progress.py`가 프로그램 좌표와 하위 진행을 기록한다. 좌표 신고(`report_step`)는 자기 좌표가 속한 회차(each 의 detail)를 버스와 티켓에 함께 동봉하고, 티켓(`common/spill.ticket_progress`)은 통째 교체가 아니라 **병합**한다 — 좌표 신고의 detail 은 신고가 품은 것으로(없으면 지움), 실행 손잡이(`resume`·`plan_hash`, `Journal.announce` 가 집히기 전 표면 티켓에 씀)는 보존(2026-10-27, 긴문장 99회차 L99-1). 회수 `note` 는 분모 `of` 가 미지(0)여도 `step N action` 좌표를 적는다(L99-2). 시작 표식(`ticket_begin`)은 스필 gc 보다 먼저 쓰고 gc 는 프로세스당 60초에 한 번이다(L99-5). `updated_at`은 마지막 진행 갱신이며 생존 증명이 아니다. 긴 단계는 갱신 없이 실행될 수 있다. 대기자 lease·프로세스 신원과 업무 진행은 구분한다. 접힌 좌표(같은 액션 연속)는 버리지 않고 보류해 액션 없는 each 의 첫 beat 앞에서 흘려 보내고, 그 each 는 둘째 행부터 detail `phase:"compute"`(note '… 뒤 · each N/M행 계산 중'), 영수증 재사용으로 끝난 호출은 좌표 `reused:true`(note '(재사용)')로 표시한다(2026-10-28, 긴문장 100회차 L100-3). HTTP 턴(`/system-ai/chat`)도 `conversation_sessions.progress_sink`로 자기 턴의 `conversation_turns.progress`에 같은 신고를 받는다(L100-5 — 종전엔 WS 채팅만). 가드: `test_each_progress_visibility.py`(spill 단위 + 실 Runtime·티켓 교차), `test_progress_to_chat.py`, `test_long_completion.py`.
  병렬 신고는 번호 할당부터 버스·티켓 발행까지 순서를 지키며, 늦게 회수한 이전 호출의 영수증은 최신 좌표를 덮지 않는다. 다른 가지의 호출이 실행 중이면 `phase:compute`로 마지막 액션의 종료를 암시하지 않는다. HTTP/WS는 `supervision_bus.ProgressSink`의 좌표 기억·접기·발행·종료 규율을 공유하고, 턴 마감은 진행을 비운다. 채팅 카드의 WS 수신과 세션 복원도 `reused`를 보존해 재사용·계산 중을 표시한다(100회차 재감사, `report.md` §8).
- 실행은 워커 스레드에서 돈다(`asyncio.to_thread`) — 블로킹 핸들러가 이벤트 루프를 잡으면 그 대기를 풀어줄 요청 자체를 못 받아 자기교착한다.

### 몸 사이 소통 (/nodes) — api_nodes.py
- `GET /nodes/card` - 내 **명함**(capability card): 레지스트리 파생 desc-프로젝션(표준 코어 제외·params 미포함·몸 인식 필터·`dictionary_hash`)
- `POST /nodes/ask` - 이웃 몸의 **자연어 부탁** 수신 → 자기 사전으로 컴파일→실행→통화 회신(1회 자가교정, 어휘 밖=정직 거절). 어휘 진입점은 `[others:ask]`
- 신뢰=이웃 등급(`body_trust`) 게이트. 몸 사이 전용 특권 배관은 두지 않는다.

### 등록 손발 (/limb · /remote-pcs)

- 휴대 헬퍼: `POST /limb/connect` 등록 · `POST /limb/poll` 봉투 롱폴 · `POST /limb/result` 결과 회신. 휴대 발급·폐기는 `[self:limb]`, 실행은 `[limbs:guestpc]`를 사용한다.
- 상주 PC: 공용 USB 등록 후 장치별 자격·설치 신원을 사용한다. 조종실은 화면 공유·헬퍼 교체·등록 해제를 제공한다. 사용자 로그인 범위로 실행하며 최소 연결과 미디어 구성요소 설치를 분리한다. [헬퍼 계약](../../helper/README.md).
- Android: USB 최초 등록 뒤 `adapter:indiebiz-v1`의 `op:ibl`로 폰 실행기를 호출한다. `info`는 장치 정보, 판본 2 IBL의 동기 `.result.value`는 업무 값이다. 판본은 허브 관문(`resident_pcs.submit`)이 폰·PC 가리지 않고 밝히므로 `code` 문자열에 `#!ibl edition=2` 머리가 없어도 된다. [원격폰 교재](../guides/remote_phone.md).
- 원격 장기 작업은 준비 결과의 device_id·workspace와 접수증을 이어 쓴다. 동기 실행도 실제 실패와 대기 종료를 구분한다. 대상 PC의 `scripts/remote_steps.py`는 argv 단계·검증·실패 원문·재개를 보존하고 `remote_install.py`는 IndieBiz 업데이트 계획을 만든다. 부팅은 `scripts/remote_boot.py`가 종료까지 소유하는 제한 시간 검사로 확인한다. [원격 실행](../../docs/REMOTE_EXECUTION_CONTINUITY_2026_10_13.md) · [설정 검증](../../docs/REMOTE_PC_SETUP_VERIFICATION.md).

### 조작면 제어 드라이버

`data/scripts/pc_control.py`·`android_control.py`가 공용 부품이고, macOS Safari·Chrome은
`safari_control.py`·`chrome_control.py`의 등록 스크립트다. PC 저장 함수는 본체 `__local__`과
등록 기기를 구분하며, Windows Chrome은 CDP 전용 프로필을 사용한다.
기기·실행 환경·관측 판본을 확인한 뒤 요청하고 원 접수증으로 후속 결과를 조회한다.
연결·원격 관측은 `per_run`으로 새 실행마다 다시 읽으며, 검사 중 지문 공유를 실행 결과 재사용과 혼동하지 않는다.
대상별 계약·실패 반환·검증 범위는 [아키텍처의 드라이버 표](architecture.md#조작면-제어-드라이버)를 따른다.

### 미디어 세션 (/media) — api_media.py (2026-10-13, docs/MEDIA_SESSION_CONTRACT.md)
- `GET /media/capabilities?target=` - 허브(통화·TURN·릴레이 준비) 또는 장치(camera/microphone/speaker/playback 지원·온라인·바쁨)
- `POST /media/sessions` - 생성(kind call|extension, purpose, target, tracks, delivery, request_id 멱등, content) → `{success, session}` / `{success:false, error:{code,message}}`
- `GET /media/sessions` · `GET /media/sessions/{id}` · `GET /media/history` - 활성 목록·상태·이력(토큰·SDP 없음)
- `POST /media/sessions/{id}/accept|reject|end|update|signal` - 수락(첫 수락만)·거절(block 가능)·종료(멱등)·판본 갱신·시그널 프레임
- `GET /media/ice-config` · `GET /media/health` - TURN 단기 자격·시그널링/TURN 탐침 진단
- `WS /media/sessions/{id}/ws` - 브라우저 엔진(런처 세션 인증) · `WS /limb/resident/media/{id}` - 확장 장치(등록 자격+grant) · `WS /media/relay/{room}?token=` - 릴레이 방(중계만)
- `GET /media/content/{ref}?token=` - 콘텐츠 전달(Range, 세션 grant 토큰, 세션 종료 시 무효; is_public_remote_path 등록)

폰 영상은 `video_receive`·`video_playback` 능력을 신고한다. 콘텐츠/실시간 영상 모두 실제 표시 화면이 없으면 `display_required`로 대기하고 첫 프레임 표시 뒤에만 성공을 보고한다. 재생 이동에서 원본 정지는 대상 확인 후 UI의 별도 조작이다. AI용 `미디어세션` 스크립트 반환에는 SDP·grant·TURN 자격·토큰을 싣지 않는다. 엔진 계약과 검증 범위는 [미디어 세션](../../docs/MEDIA_SESSION_CONTRACT.md)·[구현 상태](../../docs/MEDIA_COMMUNICATION_DESIGN_2026_10_13.md)를 따른다.

### 공개 표면 서빙 (브라우저 → Cloudflare Worker → 터널 → 허브)
공유 `X-Showcase-Secret` + `is_public_remote_path` 화이트리스트.
- `/h/<slug>/` 개인 포털(api_portal) · `/s/<slug>/` 공개 파일(api_showcase — 동영상 스트리밍 트랜스코드·`/sub` 자막) · `/n/<slug>/` 가족신문(api_family_news) · `/b/<slug>/` 게시판(api_bulletin) · `/r/<slug>/` 정기보고(api_report, 볼 때 렌더) · `/p/<slug>/` 공개 면(api_public_page — 선언형 앱의 모드를 익명 방문자에게 연 것. 면 = 등록부 `data/public_pages.json` 의 한 줄, 관문 = `public_pages.authorize`, 주인 화면 `/pub/admin`). 시크릿 검증은 `face_gate._check_secret` 한 벌
- 공개 면·포털 계기는 `scripts/build_surfaces.py`로 묶은 공용 앱 셸 `/p/_shell/<sha256>.js`를 쓴다. 화면은 no-store, 셸은 immutable이다. 공개 사진은 `/p/<slug>/blob`에 올리고 `blob/<id>`에서 본다. `face_media`가 사진의 메타데이터를 제거한다. 사진은 `data/public_pages_blobs/<slug>/`에 보관하며 다음 업로드 때 24시간이 지난 미참조 파일을 정리한다. 캐시에 최대 하루 더 남을 수 있다. `data/public_pages_usage.json`은 오늘의 표식별 한도와 14일 합계를 기록한다.
- 창고(노드 맨 주소): `GET /` 사람 페이지 · `GET /manifest` 기계 얼굴(JSON) · `GET /f?path=` 파일 · 쿠키 로그인. **이게 계약의 전부.**
- 몸의 주소는 `origin_host()`가 실제 서빙 얼굴에서 파생(권위=`public_face.provider`), 발급은 `cdn_provision.provision_cdn`(터널+Worker+R2 캐시).

### 이웃 창고 피드 (/warehouse-feed) — api_warehouse_feed.py, 소유자 전용
- `POST /warehouse-feed/neighbors` 등록(즉시 seed 폴링) · `DELETE …` 해제 · `POST /warehouse-feed/poll` 즉시 폴링
- `GET /warehouse-feed/feed` 타임라인(seed/new/changed) · `GET /warehouse-feed/search` 동네 전체 파일명 검색 · `POST /warehouse-feed/retweet` 리트윗(`.url` 포인터 파일)
- 어댑터: native / autoindex(nginx·Apache) / rss(HTML 자동발견) / nextcloud / page — `poll_status.adapter` 캐시, 실패 시 재감지(자가치유). **모델 호출 0**.

### 내 음악 (/music) — api_music.py
- `GET /music/stream` 부분 응답(Range 206, 소스 폴더 화이트리스트) · `GET /music/cover` 앨범아트(내장 태그→폴더 아트→SVG 폴백)
- 등록 스크립트는 `[self:script]{id:"음악보관함",args:{op:"library"}}`. 재생은 **서버 무음** — 통화의 `stream` 필드를 보는 표면의 `<audio>`가 문다.

### 작업 공간 앱 (/documents · /spreadsheets · /coding) — 2026-10-02

세 라우터 모두 주인 권한 뒤에 있다. 화면은 Electron 독립 창(`createToolWindow`) 또는 같은 해시 라우트.

- **문서** `api_documents.py`(+ 편집 엔진 입출력 `api_document_engine.py`): `GET /documents`(목록) · `POST /documents/{import|new|open}` · `GET /documents/{id}`·`/capabilities`·`/versions`·`/snapshots/{sid}`·`/references`·`/events` · `POST /documents/{id}/{operation}`(저장·사본·복구·변환·PDF 쪽 조작·OCR·제안 적용 등 문서 작업의 단일 입구) · `GET /documents/{id}/hwp-content`·`POST /documents/{id}/hwp-draft`(HWP/HWPX) · `POST /documents/engine/start`. 엔진과의 통로 `/engine-io/{session}/content|callback|plugin/...` 과 `/convert-io/{id}` 는 서명·문서 키·세션 세대·만료 ticket 을 확인한다.
- **스프레드시트** `api_spreadsheets.py`: 같은 골격(`GET /spreadsheets`, `import|new|open`, `{id}`·`versions`·`snapshots`·`events`, `POST {id}/{operation}`)에 `POST /spreadsheets/{id}/range-export`(고정 범위 내보내기 — 텍스트·계산 정책 명시).
- **코딩** `api_coding.py`: `GET /coding/state` · `POST /coding/repositories` · `POST /coding/tasks` · `GET /coding/tasks/{id}`·`/events`(사건 재구독) · `GET|PUT /coding/tasks/{id}/file`(간단 편집) · `POST /coding/tasks/{id}/{runs|verify|review|approve|apply|cancel}`.

서비스: `services/document_{workspace,office,office_ai,formats,pdf,hwp,creation}.py` · `services/spreadsheet_{workspace,files,imports,formats,changes,templates}.py` · 공통 `datastore/office_store.py`·`services/office_{sessions,resources}.py`·`resource_links.py` · `services/coding_{workspace,runs,git}.py`·`datastore/coding_store.py`·`base/coding_process.py`(OS 이음매)·`providers/coding_profile.py`.

런타임 데이터(git 제외): `data/document_workspace/`(엔진 JWT 설정 `engine.json` 은 0600 — 출력·커밋 금지), `data/coding/`(과제·사건 DB·과제별 작업 공간). 문서·시트의 편집 엔진은 로컬 ONLYOFFICE 로 loopback 에만 게시되며 원격 브라우저에는 제공하지 않는다. 운영은 `python3 scripts/manage_document_engine.py start|status|stop`(문서 앱의 **편집 서버 시작** 버튼과 같은 동작. Docker/Colima 최초 설치는 별도). HWP/HWPX 는 로컬 RHWP 엔진(`backend/static/document_hwp/`, 재현 빌드 `scripts/prepare_document_hwp.py`)이 외부 글꼴 요청 없이 편집하고, 암호·배포용·DRM 파일은 거절한다.

IBL 쪽은 `self:document`·`self:sheet` 의 세션 op 가 같은 서비스를 부른다(교재 `data/guides/document_edit.md`·`sheet.md`). 기존 `self:sheet` 의 append/update 는 공통 잠금과 읽은 파일 해시를 검사해 열려 있는 편집 창이나 낡은 읽기 위에 덮어쓰지 않는다. 형식별 지원 계약과 미완료 범위는 `docs/{DOCUMENT,SPREADSHEET,CODING}_APP_DESIGN_2026_10_02.md` 의 '구현 상태'.

### 연구 프로젝트와 내장 브라우저

연구 대화·질문은 기존 `self:project`의 `thread_*` 연산, 자료실은 `self:notebook`의 `project_ref`·`thread_ref` 범위를 사용한다. 실행 신원은 `base/research_context.py`, 실행은 `cognition/research_runner.py`, 자료 획득은 `services/research_capture.py`·`research_library.py`, 원문·질문·근거 원장은 `datastore/research_store.py`·`research_questions.py`·`research_evidence.py`가 맡는다. 정본은 각 프로젝트의 `conversations.db`와 `research/objects`이며 FTS 색인은 복구 가능하다. [연구 사용·복구](../guides/research_project.md) · [질문 판본](../guides/research_questions.md).

연구 질문 요약은 `revision_digest`·생략 필드/참조와 상세 회수 경로를 보존한다. 검수는 `research_review`의 주장별 원문 구간과 질문 판본을 함께 받으며, 질문 또는 읽기 영수증 판본이 바뀌면 snapshot을 무효화한다. `segments`의 좌표는 해당 읽기 영수증의 문자열 기준이며 원 문서 전체 좌표가 아니다. 일반 프로젝트의 심층연구는 실제 대화/과제 신원으로 자료실에 연결하고, 시스템 AI·회원의 자동 자료실 연결은 미지원 상태로 남긴다. [연구 능력 계약](../../docs/RESEARCH_ABILITY_REPAIR_2026_11_04.md).

연구 결과의 비용은 `datastore/research_measurement.py`와 `scripts/measure_research_result.py`가 기존 에피소드·호출 계보를 읽기 전용으로 집계한다. 청구 신원 중복을 제거하고 캐시·추론의 부분집합을 다시 더하지 않으며, 미측정·충돌·미귀속을 보존한다. 산출물 SHA-256에 같은 판본의 사람 검토 기록을 연결할 수 있다. 모델을 재호출하거나 운영 DB를 고치지 않는다.

내장 브라우저는 기존 `limbs:browser`의 `driver:embedded`다. Electron main이 등록한 포식 탭만 제어하며 로컬 연결·계정 금고·인증 인계를 담당한다. DOM 본문은 cursor로 이어 읽고 수집 범위와 출처를 보존한다. 변경 적용에는 Electron 재시작이 필요하다. [브라우저 설계와 지원 연산](../../docs/EMBEDDED_BROWSER_AGENT_DESIGN_2026_10_12.md).
본문 수집이 만든 임시 탭은 종료 시 화면 목록에서도 제거한다. 수집 때문에 열린 브라우저 패널은 마지막 임시 탭이 닫히면 자동으로 닫고, 이미 열려 있던 패널이나 사용자가 조작을 이어받은 화면은 유지한다. 탭 생성 중 탐색 실패도 임시 탭을 정리한다.

### 알림 도달 (notify_dispatch)
- 수신 단일 관문(`channel_poller._save_message_to_db`) 직후 `notify_dispatch.notify_user()` — ①알림함 기록 ②런처 연결 시 `/ws/launcher` `show_notification`(`api_websocket.send_launcher_command_sync`, 워커 스레드 안전) → Electron OS 네이티브 알림+배지 ③미연결이면 `desktop_notify.py`(의존성 0 — osascript / PowerShell WinRT / notify-send). `[self:notify_user]` 도 같은 관문을 쓴다.
- ★웹 푸시(경로 C)와 클립박스(`/launcher/clipbox`)는 둘 다 **은퇴**(2026-07-28~08-01): 전자는 같은 origin 다중 PWA 의 알림 위임 때문에 실기기 도달 실패, 후자는 '폰으로'가 종전 푸시 큐로 원복.

### 의식 시스템 (/world-pulse) — api_config.py에서 라우팅
- `GET /world-pulse/consciousness` - 최근 의식 펄스 조회 (hours 파라미터로 시간 범위 지정)
- `GET /world-pulse/self-checks` - 최근 자가점검 결과 (hours 파라미터로 시간 범위 지정)
- `GET /world-pulse/health` - 시스템 건강 요약 (서비스 상태, 액션 성공률, 최근 펄스)
- **실행 통합 조회**(`api_execution_trace.py`, `api_config` 라우터에 합류, 2026-09-11): `GET|POST /world-pulse/episodes/{episode_id}/trace`(개요 페이지 — 사건·현재 DB 상태·런타임 관측·측정 토큰·부모/자식·출처별 상태, HMAC 커서 15분·프로세스 교체 시 만료) · `POST …/trace/document`(원문 페이지 — 명시적으로 열 때만, 서버 발행 참조) · `POST /world-pulse/execution-trace`(project/owner + `task_id` 또는 `run_id` 직접 질의) · `POST /world-pulse/execution-trace/document`. POST 는 읽기 전용(긴 커서를 URL 에 싣지 않음, 부작용 0). `missing`→404 · `forbidden`→403 · 인증 미확인→401/503 · 읽기 실패→503 · 형식 오류→422, 일부 출처 실패는 200 안의 출처 상태/`partial`. 전역 `remote_access_guard` 에 더해 라우터 자신의 의존성 `launcher_access` 가 fail-closed 로 재확인하며 공개 경로에 등록하지 않는다(회귀 `test_execution_trace_api`). 기존 `/world-pulse/episodes/{id}/trajectory` 는 호환 유지. 문제공간차트가 남은 실행은 개요의 `path`에 차트를 줄인 글·걸음별 원문 범위(`charts`)·`read_context`(당시 판단의 원문이며 지금의 승인을 특정하지 않는다)를 싣고, 차트 원문 페이지에도 `read_context`를 붙인다(2026-12-01). 주행기록 화면에서 걸음 번호를 열면 그 범위만 읽고, '이 걸음의 답장 참조 복사'는 `[[chart-step:<에피소드>:<판본 지문>:<걸음>]]` 한 줄을 만든다 — 원래 대화에 붙인 다음 줄의 답에는 `chart_reply`가 같은 대화의 완료 에피소드·마지막 판본을 검증한 뒤 그 걸음 하나를 실행 입력에 복원한다(새 라우트 없음).

### WebSocket (실시간 스트리밍)
- `ws://127.0.0.1:8765/ws/chat/{client_id}` - 실시간 채팅 (스트리밍)
- 라우트(`api_websocket.py`)는 인증·수신·명령 분배만 남고, 인지 실행·대화/과제 기록·스트림 전달은 `backend/services/chat_streams.py`(실행 서비스, 2026-09-11 `fc62497f`)가, 런별 취소 이벤트·조종 대상·연결 소유는 `services/chat_runs.py`(`a21cf016` — 취소와 연결 교체를 분리)가 소유한다. 원격(터널) 접속은 연결 시와 후속 명령 모두 런처 세션 인증을 받는다(`a79aeab0`).

## 스트리밍 이벤트 타입
| 타입 | 설명 |
|------|------|
| `text` | 텍스트 청크 (실시간) |
| `tool_start` | 도구 실행 시작 |
| `tool_result` | 도구 실행 결과 |
| `thinking` | AI 사고 과정 |
| `final` | 최종 응답 |
| `error` | 에러 발생 |

### 의식 감독·검수의 실행 조건

- `conscious_supervisor`는 의식이 활성인 턴의 계획·중간 감독과 선택된 독립평가를 연결한다. 기준의 존재만으로 별도 검토를 켜지 않으며, 의식 없는 EXECUTE는 도구 실패·쓰기·장시간 실행에도 감독·최종평가로 승격하지 않는다. 실패 기록만으로 종료한 실행자를 다시 호출하지 않는다. `execution_turn.claim_followup`이 능력 교정의 추가 실행 소유권을 확인한다.
- 현재 문제 규정은 `reframe.TurnChannel.current`가 소유하고 감독자가 같은 채널을 참조한다. 최초 인계·실행자의 reframe·중간감사의 REWORK가 같은 명령 표현과 규정 채택 경로를 사용한다. 의식의 전문가 접근은 `capability_focus.hint`로 전달하고, 심층연구 최초·중요 개정은 `research_planning.prepare`에서 가이드 기반 계획 본문을 한 번 작성·저장한다. 기존 계획이 유효하면 추가 작성 없이 현재 본문을 인계한다. 중간감사는 방향 수정만 전달하며 keep/patch/revise 프로토콜이나 계획 재심사는 없다. 규정 변경 시 평가 기준 캐시를 무효화하며 보완 인계와 다음 턴 기억도 현재 규정을 읽는다.
- 연구계획 출력의 정정은 같은 후보에 변경 필드만 병합하며 생략한 계획·규정을 보존한다. 본문 부분 수정은 기존 `research_plan_patch`를 쓴다. 가이드 이름의 산문 언급은 거절하지 않고 교재 전달은 `guide_files`가 담당한다. 출력 검증과 파일 게시를 분리해 취소·판본 충돌·저장 실패가 계획 재생성을 유발하지 않는다.
- `supervision_bus`는 agent+task로 구분한 실제 도구 경계다. 의식의 직접 실행은 실행자가 멈춘 경계에서 동일한 기존 도구·권한으로 수행한다. MCP 연결은 `/ibl/supervision`, Claude Code 네이티브는 `supervision_hook.py`를 사용한다. 판본을 확인한 Codex·Claude Code 주 실행에는 사용자 지시와 감독 조언을 열린 연결로 보낸다(`base/live_cli.py`, 끄기는 `INDIEBIZ_LIVE_CLI=0`). 그 밖의 Codex 실행은 다음 MCP 경계까지 지연될 수 있다. [실시간 입력](../../docs/LIVE_EXECUTION_INPUT_DESIGN_2026_12_21.md)
- 중간 관찰의 모델 잠금은 실행을 막지 않는다. 시작 예고는 진척이 아니며, 확정된 지시만 실행 경계에서 전달한다. Claude Code의 응답 ID별 중간 usage로 예산을 갱신한다. `state`는 변경분, `evidence id=ibl:node:action`은 현재 액션 계약이다. 턴 전체 비용은 작업대 `cost.json`, 응답 이후 기억 후처리는 `postprocess.json`이다.
- 검토할 응답·제출물·공개 대기 초안은 `data/spill/supervision/<turn-id>/`의 작업대에서 판본과 지문을 확인한다. 입력 초과·읽기 실패·평가 중 변경은 미완료로 기록한다.
- `episode_summary.evaluation_result`: 승인 `ACHIEVED`, 검토 미달 `NOT_ACHIEVED`, 검수 불명 `UNKNOWN`, 검수 미실행 `NULL`. 2026-10-26부터 검수 승인(`review_status`)과 원 목표 달성(`goal_status`, 같은 평가 호출의 `GOAL_OUTCOME`)을 따로 보존하며 `ACHIEVED` 표시는 검수 승인이다. 실제 행동·근거·판정은 `supervision.*`와 `validation.completed` 사건으로 연결한다.
- 설정은 `world_pulse_config.json`의 `conscious_supervisor` 객체. `budget_mode=soft`가 기본이며 계획·중간 점검 몫을 분리하고 소프트 초과는 추가 탐색을 막되 진행 중 판정을 버리지 않는다. 선택된 최종 검토는 한 번 수행하며 호출 시간 한도를 적용한다. 명시적 `hard` 모드는 구형 엄격 배분을 유지한다. 기본값의 정본은 `conscious_supervisor.DEFAULTS`다.
- 전체 작업의 실제 제한은 선택 설정 `agent_resource_limits.{hard_token_limit,deadline_s}`다. 기본은 둘 다 미설정이며 실행·의식·내부 원샷의 공통 원장으로 집계한다. 캐시를 포함한 input+output 관측량이며 금액이 아니다. CLI 내부의 사용량 보고 지연 때문에 개별 API 요청 직전의 정확한 한도 보장은 아니다.
- 감독은 대상 오류·목표·작업의 유효 조건으로 지시 신선도를 판단한다. 무관한 크롤링 진척은 기존 지시를 무효화하지 않는다. 반복은 최근 24회 안의 최대 8호출 순환 비교와 실행 수명 안의 동일 입력·실제 결과 관측으로 세며, 실제 진행·새 결과가 이슈 세대를 닫는다(2026-10-24·26). `supervision_checkpoint`를 반환한 제작 사전 검사에서는 실행 경계가 잠시 멈추고 읽기 검수가 가능하다. 재사용 검수는 파일·의존 입력·명시한 검사기 파일·기준 지문과 범위를 대조하며 최종 승인을 대신하지 않는다.
- 감독 없는 GoalEval 경로도 의식이 선택한 독립 검토에 같은 평가 입력을 사용한다.

`final_evaluator.prepare`는 사용자 목표·명시 정정과 최종 답변, 답변이 가리키는 로컬 제출물 및 공개 대기 초안·알림을 고정한다. `supervisor_content.discover`는 셸·IBL·네이티브 편집기 등 어떤 경로로 만들었든 답변에 명시된 파일을 직접 읽는다. PDF·워드 등은 `document_converter`로 글자를 뽑고, 주인 턴은 공유창고의 파일도 읽는다. 읽지 못한 파일은 빼지 않고 `error`로 적는다(2026-12-25). 실행 기록과 인용 원문의 검증은 작업 중 실행자가 맡는다. 평가자는 최종 응답과 예산 안에서 제공한 제출물을 한 번 비교하며, 판정과 그 사유를 남긴다. [최종 목표·결과 비교 계약](../../docs/FINAL_GOAL_RESULT_COMPARISON_2026_11_07.md)

## IBL 도구 — execute_ibl

모든 에이전트는 `execute_ibl(code='[node:action]{params}')` 단일 도구로 IBL을 호출. 6노드(sense/self/limbs/others/engines/table) 전 액션의 정의·카테고리·라우팅 방식은 **ibl.md** 참조(액션 수는 아래 '물리적 구조'의 빌드 파생 수치).

예시:
```
execute_ibl(code='[sense:stock]{op: "quote", ticker: "AAPL"}')
execute_ibl(code='$r=[sense:search]{query:"AI"}; [self:write]{path:"result.md",content:json($r)}')
execute_ibl(code='[sense:stock]{op: "quote", ticker: "AAPL"} & [sense:stock]{op: "quote", ticker: "MSFT"}')

# 고차 문장 — 목록의 각 행은 $it, 인덱스는 $i
execute_ibl(code='$r=[sense:search]{query:"AI"}; $r.items >> [table:each]{mode:"effect"} { [self:notify_user]{message:$it.title} }')

# 도구 결과를 값에 담아 Bool 식으로 분기하는 예. 인자·보간 안의 호출도 현재 식 규칙으로 조합할 수 있다.
execute_ibl(code='$s=[sense:host]{op:"status"}; [if:$s.cpu_percent>80] { [self:notify_user]{message:"CPU 과부하"} }')
```

문법 정본은 **ibl.md**, 주 작성 교재는 `data/guides/ibl_composition.md`, 상시 실행기 교재는 `data/common_prompts/fragments/12_ibl_only.md`(에이전트 + 조종실 번역기 공용, **캐시 없음 = 수정 즉시 라이브**)다. 새 저장 코드는 `#!ibl edition=2`, 실행 전 검사는 `check:true`를 쓴다. 표현식 파싱과 값 의미론은 `backend/common/`이 소유하며 현행 IBL 파서와 컴파일러가 이를 사용한다.

**어휘 등록**: 실행기는 코어·기본 묶음을 빌드한 `data/ibl_nodes.yaml`과 설치한 부품의 `data/parts/.catalog.json`을 합쳐 읽는다. `api_registry.yaml`은 내부 API 연결 정의이며 독립 액션을 추가하지 않는다.

**인프라 노드 (항상 허용)**: `self`, `others`, `table` — 모든 에이전트에 자동 제공. 노드 yaml의 `always_on: true` 플래그가 단일 소스 (`ibl_access._always_allowed()`가 레지스트리에서 읽음, 노드 on/off 기능의 토대)

## 설정 파일 위치

공용 등록부에 이 기기의 등록을 더해 읽는 곳은 두 군데다. 스크립트는 `data/scripts/registry.yaml`과 `registry.local.yaml`을 합치며, 양쪽에 같은 이름이 있으면 오류를 낸다. 가이드 목차는 `data/guide_db.json`과 `data/guide_db.local.json`의 항목을 함께 읽는다. 두 로컬 파일은 Git 추적 밖에 둔다.
- **모델 기어 (계기판 변속)**: `data/model_gear.json` — 현재 기어(절약/균형/최대) + 프리셋(기어 × 축 → 티어) + 에이전트 핀(overrides). `backend/base/model_resolver.py`가 *역할 → 축 → 기어 → 티어*로 해소하고 매 호출 읽기(핫리로드). 아래 3개 티어 설정은 이제 **모델 슬롯**(고급=system_ai 재사용)이고, 어느 축이 어느 슬롯을 쓰는지는 기어가 정함. 에이전트별 모델 설정은 폐지(yaml provider/model/apiKey 무시, 모델·키 모두 티어 상속).
- **고급 AI 슬롯 (구 '본격' / 시스템 AI config 재사용)**: `data/system_ai_config.json`
- **중급 AI 슬롯**: `data/midtier_ai_config.json`
- **경량 AI 슬롯 (원샷=분류·평가·증류 등)**: `data/lightweight_ai_config.json`
- **이미지 모델 선택**: 이미지 읽기·채점(`image_read` 두 op, `system_ai_call(role="execution", images=...)`)은 `resolve_image_execution()`으로 실제 실행 모델·핀·수리 승격을 우선한다. 이미지 입력 능력은 티어/핀 설정의 `input_modalities` 또는 `data/model_input_capabilities.yaml` 관측표로 확인한다. Codex 선택자의 추론 옵션(`:high` 등)은 실행 공급자와 같은 파서로 분리해 모델 능력을 비교하며 실제 실행 옵션은 보존한다. 미지원·미확인 때 `modality.image`가 가리키는 별도 비전 설정을 사용하고, 유효한 대체 모델도 없으면 채점을 실패로 반환한다. 긴 실행 이력은 재전송하지 않는다. 이미지 추출은 별도 비전 설정을 사용한다. 최종 시각 검수(`get_image_evaluation_provider`)는 이미지 지원이 확인된 평가 축 모델을 우선하고 준비된 비전 슬롯으로만 대체한다. `model.image_route` 사건에 실제 모델과 선택 사유를 남긴다.
- **조종실 모델 조회**: `GET /model-gear`의 `axis_info`는 역할 설명, `sensory_models`는 이미지 채점의 현재 모델·비전 대체 모델·오디오 두 모델·그 밖의 모달리티 슬롯을 노출한다. `services/model_settings_view.py`가 설정을 읽고 비밀키 없는 필드만 응답하며 조회에 AI 호출은 없다. 데스크탑·원격 조종실이 같은 응답을 표시한다. 저장 키 `평가`는 화면에서 **보조 AI**, 의식 토글은 **최초 숙고**로 표시한다. 정본 설계 = `docs/MODEL_GEAR_DESIGN.md`.
- **스위치 목록**: `data/switches.json`
- **프로젝트 목록**: `projects/projects.json`
- **프로젝트 에이전트**: `projects/{id}/agents.yaml`
- **시스템 AI 대화 이력**: `data/system_ai_memory.db` (SQLite)
- **시스템 AI 심층메모리**: `data/system_ai_state/memory_system_ai.db` (SQLite, 시맨틱 검색)
- **프로젝트 에이전트 심층메모리**: `projects/{id}/memory_{agent}.db` (SQLite, 시맨틱 검색)
- **World Pulse DB**: `data/world_pulse.db` (SQLite — pulse_log, self_checks, action_health, episode_log, episode_summary, trajectory_event, ibl_code_corpus[IBL 문장 원문·성공/실패 누계, 2026-09-06])
- **대화 이력**: `projects/{id}/conversations.db` (SQLite)
  - `messages.message_time`은 SQLite `CURRENT_TIMESTAMP`의 UTC다. 대화 API는 시간대를
    명시한 ISO 8601(`Z`)로 전달하고 화면은 기기의 현지 시간으로 표시한다. AI용 이력은
    서버 현지 시간과 UTC 오프셋을 함께 붙인다. 저장 원문을 시간대에 맞춰 이동하지 않는다.
    [대화 시간대 수리](../../docs/CHAT_TIMESTAMP_TIMEZONE_2026_09_21.md).
- **도구 패키지**: 기본 = `data/packages/installed/{tools,extensions}/`(추적 사전집 `ibl_nodes.yaml` 은 여기서만 빌드된다), 선반 = `data/packages/not_installed/`(설치할 수 있는 원본 — 빌드도 실행기도 읽지 않는다), 이 몸에 들인 부품 = `data/parts/<id>/` 와 부품 사전 `data/parts/.catalog.json`(추적하지 않는다, 2026-12-04). 보유 = 기본 + 들인 부품. **몸별 활성 원장**: `data/vocabulary/activation.json`(`vocabulary_state.py`, `{revision, active:{묶음:bool}, desktop}` — 활성 선택의 유일한 정본, 최초 이관 뒤 폴더명은 활성 의미 없음, PC·폰 비동기화, 2026-09-13). **어휘 보호 선언**: `data/vocabulary_policy.yaml`(`standard_nodes`·`required_packages`·`bundle_splits` — 분리된 묶음이 원본의 선택·배치를 한 번 계승)
- **비즈니스 DB**: `data/business.db` (SQLite)
- **함수 원장**: `data/workflows/catalog.json` + `revisions/<함수 id>/<판본>.yaml` — 이름 붙은 함수(관용구) 정의의 유일한 주인(`function_store`). 상시 소개 선정은 같은 폴더의 `introduced.json`(`function_exposure`), 실적은 `capability_history`가 판본별로 센다
- **임베딩 모델**: 심층메모리·노트북·블로그 검색은 `jhgan/ko-sroberta-multitask`를 쓴다. 런타임(sentence-transformers·sqlite-vec)이 없으면 첫 기동 때 `embedding_runtime_provision`이 설치한다(`INDIEBIZ_EMBEDDING_RUNTIME_AUTO=0`으로 끔)
- **폰 컴패니언 피드 DB**: `data/phone_notifications.db` (SQLite — 알림·위치·걸음. `backend/services/phone_notifications.py`가 NIP-17 수신분 저장, 인가 폰 신원은 `data/phone_agent.json`). 조회 API `/phone/notifications|locations|steps` (`backend/surface/api_phone.py`).
- **NIP-17/NIP-44 모듈**: `backend/base/nip17.py` (gift-wrap DM) + `backend/base/nip44.py` (암호화, 공식 테스트 벡터 150/150). channel_engine 송신은 NIP-17, 수신은 NIP-04+NIP-17 병행 fan-out
- **외부 API 키 (`.env`)**: 패키지 핸들러가 외부 서비스 호출 시 `.env`에서 로드. 예: `NANET_API_KEY` — 국회도서관 국가학술정보(LOSI) OpenAPI (losi-open.nanet.go.kr, 연구자·학위논문 검색 `[sense:researcher]`·`[sense:paper]{source: "nanet"}`, study 패키지, auth_manager 'nanet' 레지스트리).
- **OpenAlex 논문 검색**은 `study` 패키지에서 `OPENALEX_API_KEY`가 설정되면 Bearer 인증으로 요청하고, 비어 있으면 인증 헤더를 생략한다. arXiv 검색과 재시도는 같은 프로세스의 요청 간격을 공유한다. [학술 원천과 검색 가이드](../guides/web_search.md)
- **IBL 노드 정의 (소스)**: `data/ibl_nodes_src/{meta,sense,self,limbs,others,engines,table}.yaml` — 단일 진실 소스, 직접 편집. op-bearing 액션은 `ops: {default, values}` 블록 의무.
- **IBL 노드 정의 (빌드 산출물)**: `data/ibl_nodes.yaml` — `scripts/build_ibl_nodes.py`로 생성, 런타임 로드, 직접 편집 금지
- **웹앱 등기부**: `data/webapps.json` — **파생 밖 예외만** 담는 수동 보충분(원장 아님). 진실 소스 7곳(포털·게시판·가족신문·공개파일·정기보고·web-builder `sites.json`·`outputs/web-projects/*/wrangler.toml`)은 `data/packages/installed/tools/system_essentials/webapp_registry.py` 가 매 호출 재계산. 어휘 `[self:webapp]{op}`.
- **이웃 창고 둘러보기 시드**: `data/warehouse_directory.json` — 장르별 후보 목록(자가 생성·사용자 편집 가능). live 경로는 Neocities 태그 브라우즈를 요청 1회로 파싱.
- **IBL 검증 게이트**: `scripts/git-hooks/pre-commit` (commit 시점) + `world_pulse_health.run_daily_health_check` (**하루 1회** — `scripts/ibl_health_check.py` 를 subprocess 로 돌려 §1A 정적·§1B fixture 통화·§1C 골든 파이프를 `self_checks` 에 기록, `__static__:ibl_consistency` 식별자. AI 0)
- **이음매 가드(액션 아닌 것의 시민권, 2026-07-25~26)**: `scripts/check_event_loop.py`(async 본문의 동기 블로킹 = 자기교착 부류) · `scripts/check_public_routes.py`(공개 노출 ↔ 인증 대조 — 오라클은 살아있는 `app.routes`, 공허한 통과 금지) · `scripts/check_win_portability.py`(유닉스 전용 stdlib 무가드 import — ★위험지대는 `data/packages/`) · `scripts/ci_import_smoke.py`. pre-commit + `.github/workflows/`(우분투 정적 스캔 + windows-latest 부팅 등가 스모크 + **신선 clone** 게이트).
- **경로 펼침 단일 해소점 (2026-09-02)**: `backend/base/runtime_utils.expand_body_path` — `~workspace/…`(몸의 기준 경로 = `get_base_path()`)·`~` 를 펼치는 유일한 자리. IBL 표면의 경로 파라미터는 전부 이 함수를 지난다(`scripts/check_body_path_expansion.py`, pre-commit — 직접 `expanduser` 금지, 예외는 `# path-ok: <사유>`). 셸 표면은 `$INDIEBIZ_BASE_PATH`(api.py 가 부팅 때 수출). 언어 조항은 ibl.md scope 절.
- **부팅 관측**: `backend/datastore/boot_status.py` — lifespan 의 '실패(무시)' 블록 10개를 성패 계측, `/world-pulse/health` 의 `boot` 절로 노출(하나라도 실패면 overall=degraded).
- **표준 코어 경계 (설치·업데이트 이음매, 2026-07-10~)**: `data/core_manifest.json` — 코어 vs 사용자(어휘·앱) 경계의 **단일 진실**. `scripts/build_core_manifest.py`가 **git 추적 집합**(=배포에 딸려오는 것)에서 파생·커밋한다. 패키지 목록은 `installed/`의 추적 묶음에서 배포 제외 표시를 반영해 만든다. 손목록 없음. **opt-out**: 개인 패키지·앱·절차를 커밋해도 코어에서 빼려면 `<패키지>/.origin` 파일에 `user`(계기 yaml 최상위 `origin: user`, 등록 스크립트는 `data/scripts/registry.yaml` 항목의 `origin: user` — 2026-09-02, 매니페스트 `core.scripts`·설치 필터 `!scripts/<파일>` 로 집행). 런타임 origin은 `backend/package_manager.resolve_package_origin()`가 이 매니페스트로 해소해 `/packages` 응답에 `origin: core|user` 노출. **가드**: pre-commit + `build_ibl_nodes.py --check`에 core_manifest·dist_filter 신선도 합류.
- **설치 파일 필터 (코어 기준 배포)**: `scripts/build_dist_filter.py` — `frontend/package.json`의 electron-builder `data` 필터에서 sentinel(`!__GEN_START/END__`) 구간을 매니페스트 주도로 생성(비-코어 패키지·계기 제외 + 개인 크러프트 `.fuse_hidden*`·최상위 `*.md/*.html/*.png`·`*.bak*` 제외). 기존 secret 손목록은 보존(순수 추가). `npm run electron:build*`가 `dist:filter`(predist=매니페스트 재생성)를 프리스텝으로 실행. **2026-09-06 원천 교체**: data 항목의 `from` 이 `../data` 통째가 아니라 **git 추적 스테이지** `frontend/.dist_stage/data`(`scripts/build_dist_stage.py`, `dist:stage` 프리스텝, 정본과 inode를 공유하지 않는 독립 복사)다 — 개발 몸의 173개 최상위 항목 중 추적은 28개뿐이라 denylist 로는 백업 8.9G·쇼케이스 5.1G·개인 원장·기억 트리가 새어 로컬 빌드가 18GB 가 됐다(DMG 복사 중 사망). 스테이지 재생성은 기존 하드링크도 제거하고 현재 정본 바이트를 독립 복사한다. 정본 문서 쓰기와 배포 사본의 내용·권한 변경이 서로 영향을 주지 않는다. 되돌림은 `build_dist_stage.py --check`(pre-commit)가 막는다.
- **git 경로 업그레이드 레시피**: `scripts/update.py`(bootstrap.py 의 짝, 2026-09-02) — 코어 패키지의 사용자 배치(installed↔not_installed, git 기본과 다른 것)를 걷었다가 `git pull --ff-only` 뒤 다시 놓는다. 켜고 끄기는 2026-09-13부터 활성 원장이, 넣고 빼기는 2026-12-04부터 `data/parts/` 가 맡아 폴더를 옮길 일이 없다 — 이 단계는 손으로 옮겨 둔 몸에만 걸리고, 당기는 동안만 배치를 비운다. 실패 시 배치 원복·정직한 중단(stash 없음). 양쪽에 다 있는 패키지(맨손 pull 의 흔적 — 상류가 고친 파일만 옛 자리에 되살아난 반쪽)는 충돌로 신고. requirements 변경 시 .venv 재설치. 상류 은퇴 패키지는 신고만.
- **모델 프로바이더 카탈로그**: `data/ai_provider_catalog.yaml` — 프로바이더별 env 변수·CLI 명령·로그인 흔적·로컬 tags URL·기본 모델(세계의 명사=데이터). `model_resolver.env_var_for_provider` 와 온보딩 후보 탐지가 읽는다. 새 벤더는 코드가 아니라 여기.
- **스키마 버전 레지스트리**: `backend/datastore/schema_migrations.py` — SQLite `PRAGMA user_version` 기준, DB 이름별 `(version, 설명, fn)` 목록. 각 DB 모듈 `_init_db` 가 CREATE TABLE 뒤 `apply()`. 한 버전=한 트랜잭션, 실패=예외(반쯤 적용 금지 → 서브시스템 실패로 boot_status 기록). 옛 `migrate_storage_action.py`·`migrate_cctv_action.py` 의 DB 부분은 v1 로 흡수·은퇴.
- **업데이트 시 사용자 보존 규칙 (`frontend/electron/userdata_sync.js`, 2026-09-02 트랜잭션화 — 종전 `bootstrap.js` `initUserData` 위임)**: 덮어쓰기 전 원본을 `data/_backups/<날짜>_upgrade/files/` 로 뜨고 저널(`journal.jsonl`, `{op, path, backup}`)에 한 줄 → `data/.upgrade_pending` 표식 → 완료 시 회수. 다음 기동에 표식이 남아 있으면(도중 죽음) 저널로 되감고 재동기화. 내용 같은 파일은 무변경(같은 버전 재기동=저널 0줄). 매니페스트 `retired`(코어였다가 사라진 패키지·계기·어휘 조각, `build_core_manifest.py` 가 직전 매니페스트 차집합을 누적)는 **격리 이동**(`_backups/<날짜>_upgrade/retired/`, 실삭제 아님 — 사용자 판정). 관문=`scripts/ci_upgrade_smoke.py`(직전 태그 설치본 → 업그레이드 → 부팅·보존·롤백·은퇴, CI `upgrade-smoke`). 종전 규칙: 재설치·업데이트가 **코어 소유 파일만 갱신**하고 사용자 것은 불가침. (1) 코어 어휘 산출물(`ibl_nodes.yaml`·코어 패키지 `ibl_actions.yaml`·코어 계기 yaml)은 매니페스트 기준 강제 갱신(`makeCoreForceOverwrite`). (2) `syncPackages`는 현행 매니페스트(`edition_locations: 1`)의 기본·선반 파일을 각 배포 위치에 동기화한다. 이전 매니페스트를 읽을 때는 기존 배치 위치를 우선한다. 사용자의 활성 선택은 별도 원장에 있다. (3) 대화(`.db`)·설정(json)·사용자 직접만든(미추적) 패키지는 애초에 건드리지 않음.

## 포식 기억의 저장·관측·이관

| 구성 | 정본 위치와 책임 |
| --- | --- |
| 장소 문서 | `data/forage_surveys/<몸>/<경로>/memory.md` — 단언·안정 ID·`## 근거` 판본 JSON. 개인 자료로 Git 제외 |
| 기억 색인 | `data/forage_memory.db` — 문서에서 단언의 provenance와 적용 범위까지 재생성 |
| 관측 영수증 | 기존 Pulse DB의 `source_observations` — 주체·몸·기기·출처·조사 범위·지문, 원문 전체는 복제하지 않음 |
| 읽기 생산자 | `system_essentials/essentials_file_io.py`와 `handler.py` → `backend/datastore/source_observation.py` |
| 연결·대조 | `backend/datastore/forage_evidence.py` — 영수증 신원·주소 범위 해소와 예산 내 metadata/content 비교 |
| 문서 왕복 | `backend/datastore/forage_evidence_doc.py` + `forage_doc.py` — 근거 직렬화·충돌 감지·문서 변경 대조 |
| 장소 발견 | `backend/datastore/forage_recall_store.py` — 기존 검색 저장소에 겹치는 조각을 색인하고 장소로 합침 |

`[self:forage]{op:"recall", locus:"/absolute/path", evidence_check:"content"}`는
반환할 단언을 먼저 정한 뒤 그 근거만 대조한다. 기본값은 `metadata`이며 내용 동일성을
보증하지 않는다. `evidence_status`와 `evidence_doc`를 함께 반환한다.
기계 판본을 연결하는 직접 note는 `provenance.observation_refs`로 실제 관측을 참조한다.
AI가 적은 해시·완전성 표시는 관측 증거로 채택하지 않는다. 상태·상속·예산의 계약은
[memory.md](memory.md#포식-의미와-관측-판본-2026-10-18)를 따른다.

**기존 개인 기억 이관**은 쓰는 서비스와 문서 편집을 멈춘 뒤 저장소 루트에서 수행한다.
관리형 종료는 `.venv/bin/python3 backend/api.py shutdown --wait`를 사용한다.
백업 디렉터리는 아직 존재하지 않는 날짜·작업 이름이어야 한다.

```bash
PYTHONPATH=backend .venv/bin/python3 scripts/migrate_forage_evidence.py --backup data/_backups/YYYY-MM-DD_forage_evidence/
```

이관기는 문서 파싱과 pending projection 부재를 확인하고, SQLite backup API와
문서 트리 복사로 백업 쌍을 만든다. 옛 DB의 상세 근거를 문서에 보존하고 재색인하며,
`_gone` 보관 문서와 그 색인 행은 유지한다. 실패 시 동시 편집을 지우지 않도록 자동
복원하지 않는다. `manifest.json`과 오류를 확인하고, 재시도는 새로운 백업 경로를 쓴다.
롤백이 필요하면 모든 쓰기를 멈춘 상태에서 백업의 `forage_memory.db`와
`forage_surveys/`를 **같은 시점의 쌍으로** 복원한 뒤 그 형식을 지원하는 코드로 기동한다.
완료 후 정상 시작 경로 또는 `.venv/bin/python3 backend/api.py start`로 기동하고
`status`와 `/health`를 확인한다. `start`는 제어자로 계속 실행되는 명령이다.

문서만으로 빈 DB를 재생성한 검사와 비교 측정의 범위는
[구현·인수 기록](../../docs/FORAGE_EVIDENCE_AND_MEANING_REPAIR_PLAN_2026_10_18.md#9-구현과-인수-결과-2026-10-18)에 있다.
합성 과제의 재독 범위 측정과 실제 모델의 시간·토큰 절감은 구분한다.

## 지원 AI 프로바이더 (모두 스트리밍 지원)
`backend/providers/`: anthropic · openai · gemini · gemini_http · deepseek · exaone · openrouter · ollama · claude_code · codex
- **EXAONE**: `EXAONE_API_KEY`를 루트 `.env`에 저장하고 모델 티어·도구 AI에서 `exaone` / `k-exaone_v2.5`를 선택한다. OpenAI 호환 `https://api.exaone.ai/v1` 경로로 스트리밍·도구 호출·추론 이력을 전달한다. 텍스트 전용, 입력+출력 한도 524,288 토큰. 항상 추론하는 모델이므로 원샷/off 요청은 `reasoning_effort=low`, 일반 호출은 서버 기본값을 사용한다. 추론 토큰은 출력의 부분집합으로 기록한다. [API 문서](https://docs.exaone.ai/ko/docs/k-exaone-2.5).
- **Anthropic Claude** / **OpenAI GPT** / **Google Gemini**(HTTP 경량 경로 `gemini_http` 포함 — 폰도 쓰는 키-only 경로) / **DeepSeek**(V4 Pro·Flash, OpenAI 호환 API, 2026-07-22 신설) / **OpenRouter** / **Ollama**(로컬) / **claude_code**·**codex**(하네스 렌트)
- **아웃오브프로세스 CLI 프로바이더 두 종**(`claude_code`·`codex`, 2026-08-31 codex 신설): CLI 를 subprocess 로 띄워 JSONL 을 내부 이벤트 어휘로 번역한다. 몸통은 `providers/cli_provider.py` 의 `CliSubprocessProvider` 공유 — 세션 영속(resume·명시 리셋·유실 복구)·신원 전파(episode/run/task/origin/agent_id 를 env·헤더로)·지도 봉투 재주입·정직 표지 요약·resume 실패 폴백·과부하 backoff 가 전부 거기 산다. 벤더 파일에는 바이너리 탐지·인증 격리·이벤트 번역·도구 정책만 남는다. 둘 다 **구독 인증**이라 API 키가 없다(`model_resolver._NO_KEY_PROVIDERS`; 판정은 `provider_needs_api_key()` 한 곳에서만 — 손복사 집합은 관문 `test_cli_provider_gates` 가 금지한다). 도구 브리지는 같은 `mcp_server.py`(execute_ibl·read_guide)를 공유하며 실명도 `mcp__indiebizos__*` 로 같다.
  - **IBL 먼저, 셸은 낱말이 없는 명령에**(2026-12-23 개정, 앞선 방침은 2026-10-14의 공존): IBL로 할 수 있는 일은 IBL로 한다(2026-12-23 개정, 사용자 판정). 한 턴의 일에는 IBL의 낱말로만 닿는 것(로그인된 브라우저·등록된 기기·계정·기억)이 섞여 있어 전부 셸·Python으로 하는 길은 없고, 일부를 셸로 하면 값이 둘 사이를 건널 때마다 모델을 한 번 더 거친다. 섞이지 않는 길은 전부 IBL뿐이다. Python 계산은 `[self:script]`로 IBL 안에서 잇는다. 셸은 IBL에 낱말이 없는 명령에 쓰고 그 의미를 보존한다. 2026-10-14의 공존 방침(비슷한 어휘가 있어도 셸·네이티브 작업을 IBL로 바꾸라고 하지 않는다)은 IBL 식이 파이썬처럼 넓어진 뒤 이 방침으로 바뀌었다. 바뀐 것은 실행자에게 주는 지침이고, 어휘 중복으로 셸을 거절하던 관문은 되살리지 않는다. 이 원칙의 자리는 기본 프롬프트(`base_prompt_v7.md` means) 한 곳이다(2026-12-24) — 실행자 도구 정책과 IBL 조각은 되풀이하지 않고 도구 사실만 적는다. 자기수리 격리·대상 권한·위험 명령 승인은 실행 수단과 별도로 유지한다. Claude Code는 Read·Grep·Glob·Bash·Write/Edit와 MCP IBL을 함께 제공하고 네이티브 호출의 감독 경계는 유지한다. Codex도 셸·패치를 허용한다. 웹 획득의 기존 브리지 정책은 유지한다. `shell_shadow_gate.py`는 이미 시작된 CLI의 옛 훅을 통과시키는 호환 입구만 남기며, 새 CLI와 run_command는 이 관문을 호출하지 않는다. 도구 정책 지문 변경으로 다음 실행은 이전 강제 정책의 세션을 재사용하지 않는다.
  - **셸의 문**(2026-11-17, Codex는 2026-12-23): CLI 실행자의 셸은 자기 셸이 아니라 몸의 셸이다(`mcp__indiebizos__run_command` → `/ibl/command` → 감독 작업대 → `process_sessions.hold`). 명령은 사용자의 셸 환경에서 돈다(그 셸이 내보내는 변수 전체를 프로세스당 한 번 재고, 값은 세션 기록에 남기지 않는다). 에이전트 턴의 명령은 프로그램 원천에 쓰지 못하고(2026-12-23, macOS), 그 밖에는 가두지 않는다. 위험 명령 승인 절차를 새로 걸지 않는 것은 예전 Bash와 같다. 다만 모델 공급자의 과금 키(공급자 카탈로그의 `env` 이름)는 명령의 환경에서 뺀다 — 모델이 할 일은 원샷 질문·위임으로 간다(사용자 판정 2026-11-17, `decisions.yaml` `model-work-through-body`). CLI 실행자의 기동 환경(`cli_provider._build_env`)에서도 같은 함수(`model_resolver.without_provider_keys`)로 같은 키를 빼고, Codex에는 그 자기 셸의 환경 정책(`shell_environment_policy.exclude`)으로도 같은 이름을 준다 — Codex의 셸은 사용자 셸의 스냅숏으로 변수를 다시 얻기 때문이다. 감독 작업대가 없는 턴과 `data/world_pulse_config.json`의 `{"executor": {"claude_code_shell": "native"}}`(Codex는 `codex_shell`) 설정에서는 예전처럼 자기 셸을 쓴다. 문이 바뀌면 도구 정책 지문이 달라져 이어 가던 CLI 세션은 새로 열린다. API 실행자의 `run_command`도 같은 `hold`를 거친다(기본 셸은 그대로, 환경에서는 같은 키가 빠진다). 끝난 명령의 세션 기록은 곧바로 지우고, 접수증을 넘긴 세션은 끝난 뒤 수명(24시간)만큼 두었다가 쓸어 낸다.
  - **Codex 모델 선택**: AI 설정의 고급·중급·경량과 도구 AI 설정은 `/codex/models`로 설치된 Codex 캐시의 공개 모델과 지원 추론 강도를 읽어 선택 상자를 표시한다. 새 모델은 캐시 갱신으로 반영되며, 캐시가 없을 때도 모델명을 직접 입력할 수 있다. 선택 결과는 기존 `model` 문자열에 저장한다. 직접 입력한 표시명이나 대소문자 변형은 실행 직전에 같은 카탈로그의 정식 슬러그로 해소한다(미등록 사용자 ID는 보존). **계열 별칭**(2026-11-19): 버전 없는 계열 이름(`astra`·`sol` 처럼 슬러그의 마지막 토막)을 적으면 호출할 때마다 그 계열에서 Codex 가 가장 앞에 세운 공개 모델(`priority`)로 푼다 — claude_code 의 `opus` 와 같은 자리이고, 새 판이 나와도 설정을 고치지 않는다. Codex CLI 자체에는 별칭이 없어 `providers/codex.py` `list_model_families` 가 풀며, 계열 이름 목록은 코드에 없다(카탈로그에서 파생). 선택 상자는 '항상 최신'과 '버전 고정'을 나눠 보여 준다. 이미지 입력 능력도 Codex 모델은 같은 카탈로그의 `input_modalities` 가 먼저다(`model_resolver.image_input_support`) — 별칭이 새 판으로 넘어갈 때 관측표를 손으로 늘리지 않는다.
  - **Codex 실행 파일 탐색**: `providers/codex.py`의 `find_codex_binary`가 PATH를 우선 사용한다. 맥 GUI 실행에서는 `/Applications`·`~/Applications`의 ChatGPT 앱 내부 `Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`와 기존 `Contents/Resources/codex` 배치를 함께 찾는다. 시스템AI 스트림 오류는 최종 응답과 대화 이력에도 보존해 일반적인 '응답 없음' 안내로 덮지 않는다.
  - **응답 원장으로 라운드를 센다**(2026-09-12 `231328d0`·`cf3f1d98`): 도구 item 수로 모델 왕복을 추정하지 않고 `backend/base/codex_rollout.py` `CodexResponseLedger` 가 `~/.codex/sessions/**/rollout-*.jsonl` 의 `response_id` 를 이번 CLI 호출 이후분만 증분 조회해 `model.round`(trajectory_event) 로 기록한다. 주행기록은 `episode_summary.execution_rounds` 가 비어도 `model.round` 원장에서 같은 집계(`model_call_context.count_execution_rounds` — `execution`·`system_ai` 역할만, 배경 원샷·평가 제외)로 현재까지의 라운드와 IBL 호출 수(`ibl_calls`)를 계산하고, 진행 중 주행은 '진행 중'·'집계 대기'로 표시해 5초마다 재조회한다(데스크탑 `EpisodeJournal.tsx`·원격 `launcher_app_manual.py` 동일). 정본 `docs/CODEX_JOURNAL_2026_09_12.md`.
  - **문맥 압축 정책**: Codex는 설치된 모델 카탈로그의 최대 문맥과 `effective_context_window_percent`를 사용하고, Claude Code는 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`에 `data/model_context_windows.yaml`의 `cli_auto_compact_window_tokens`를 넘겨 모델 한도 근처에서만 압축하게 한다(CLI 기본값 `auto`는 2026-12부터 창보다 훨씬 작은 크기에서 압축한다). 크기만으로 다음 턴을 fresh 세션으로 바꾸는 조기 리셋은 기본 해제다. 명시적 새 대화·권한 지문 변경·유실 세션 복구는 유지한다. 압축 사건은 `context.compacted`로 관측한다. [모델 문맥 정책](../../docs/MODEL_CONTEXT_POLICY.md).
  - **codex 의 모델 표기 = `계열 별칭` 또는 `슬러그`, 뒤에 선택적 `:추론강도`**(예: `sol:high` = 항상 최신 sol, `gpt-5.6-sol:high` = 그 판에 고정). Codex 는 모델과 추론강도가 **별개 축**이라(`-m` 과 `-c model_reasoning_effort`), 티어 설정의 `model` 한 칸이 둘을 함께 싣는다. ★별도 설정 칸이 아닌 이유는 편의가 아니라 캐시 정합이다 — 프로바이더 캐시 키가 `bucket|provider|model|keyhash` 라, 강도가 그 문자열 밖에 있으면 같은 슬러그를 쓰는 두 티어(고급=`sol:max` · 중급=`sol:low`)가 **캐시에서 충돌해 에러 없이 강도가 뒤바뀐다**. 강도를 안 적으면 사용자의 `~/.codex/config.toml` 을 따른다(ChatGPT 데스크톱 앱이 바꾸는 값이므로, 재현 가능한 비용·품질을 원하면 티어에 적을 것). 철자가 틀리면 경고 후 무시한다. **모델 슬러그·지원 강도의 정본은 우리가 아니라 `~/.codex/models_cache.json`**(원격 갱신 캐시) — 목록을 문서에 베끼지 않는다(모델명 하드코딩은 은퇴로 죽는다).
  - `--ignore-user-config` 를 원샷 다이어트에 **쓰지 않는다**(2026-08-31 실측 기각): 같은 질문에서 17,222→16,270 토큰(5.5%)만 아끼면서 사용자의 `model_reasoning_effort` 를 빼앗아 원샷만 모델 기본 강도로 떨어뜨린다 — 경로마다 강도가 다르면 비용도 품질도 재현되지 않는다. 남는 16K 는 Codex 자신의 기본 지침·AGENTS.md·작업공간 맥락이라 이 플래그로는 못 깎는다.
  - ★**codex 는 시스템 프롬프트를 붙일 플래그가 없다**(`--append-system-prompt` 등가물 부재). fresh 턴 프롬프트 머리에 싣고 resume 턴엔 생략하므로, 프롬프트가 바뀌면 세션 키(`키#프롬프트해시`)가 바뀌어 자동으로 fresh 로 끊긴다. '새 대화' 리셋은 `providers.clear_cli_sessions_for_agent` 가 접두 스윕으로 파생 키까지 지운다.
- 모델·API 키는 **모델 기어**가 해소한 티어에서 상속(에이전트별 설정 폐지). 구체 모델 ID 는 `data/*_ai_config.json` 슬롯이 보유 — 이 문서는 목록만 유지(모델명은 빨리 낡는다). **API 키의 자리는 `.env`** 가 우선이다(`model_resolver.env_var_for_provider`/`set_env_key`, 2026-09-11 `5bb6aa43` — 저장 시 키를 먼저 `.env` 로 옮긴 뒤 설정 파일을 원자 교체하고, 옛 슬롯 파일 안의 키는 이행용 대체값, 조회는 파일을 이전하지 않는다. 설정 읽기·기본값·디스크립터·저장 전부 `model_resolver` 소유).
- ★함정: Gemini `flash-latest` 별칭은 `thinkingConfig.thinkingBudget:0` 을 400 으로 거부 — 버전 명시(`gemini-2.5-flash`) 필요.

### Claude Code 지침·응답 언어 격리

실행·의식·원샷 분기는 `--setting-sources ""`로 CLI 설정 원천을 비우고,
`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`로 CLI 자동 기억을 차단한다. 하네스의 공통 지침과
기억 조립은 유지한다. 사용자 발화의 언어는 CLI의 `language` 설정에도 전달하며,
판정할 수 없으면 키를 생략한다. 코드·실측·남은 관측 범위는
[지침 누출 감사](../../docs/AGENT_INSTRUCTION_LEAK_AUDIT_2026_10_20.md)와
[답변 언어 추적](../../docs/ANSWER_LANGUAGE_TRACE_2026_10_20.md)을 따른다.

### Tool Result 절삭
- **첫 표시**: 도구를 부른 모델의 창/20자(하한=정책값, 상한 60,000자). 창은 `model_context.active_window_tokens`가 읽고 `model_result_view.display_policy`가 정한다. 셸 출력도 같은 한도다(2026-12-24)
- **선언이 없는 결과**: 액션당 16,000자(`ibl_result_transport.PER_ACTION_CHARS × _action_count`). 넘친 본문은 `result_ref`로 이어 읽는다
- **Claude Code의 별도 문턱**: MCP 결과가 50,000자를 넘으면 파일로 떨어진다. `mcp_server.py`가 도구마다 `_meta["anthropic/maxResultSizeChars"]`=400,000을 선언해 피한다. [모델 입력 수리](../../docs/MODEL_INPUT_REPAIR_2026_12_24.md)
- **계기: 결과천자**(2026-08-28) — 등록 스크립트 `에피소드통계` 가 에피소드별로 **모델이 도구 결과로 읽은 문자수**를 낸다. `tool_result` 줄의 보이는 몫 + 절단 표식 `(+N자)` 의 숨긴 글자수 = 정확값(로그 절단은 기록을 자른 것이지 모델이 받은 결과를 자른 게 아니다). 옛 `...` 행은 하한 표지 동반, 결과 줄이 없는 in-process 방언은 `None`(0 과 구분).
- **왜 재는가**(8월의 값이다. 2026-12-24 사용자 판정은 읽을 것을 한 번에 주고 AI 호출을 줄이는 쪽이다): 15일 실측에서 도구 실행은 총 시간의 한 자릿수 %이고 거의 전부가 모델 왕복인데, **왕복당 모델 시간이 읽는 양에 따라 20~28초로 움직였다** — 속도의 지렛대는 왕복 수가 아니라 읽은 문자수다. 처방은 목록·후보를 표 꼬리로 얇게 흘리고 원문 정독은 선별 통과분에만 하는 **읽기-접기**(내용 판단에 필요한 정독까지 접는 것은 아니다).

### 감각 전처리 (Sensory Preprocessing)
- 액션 출력을 경량 AI로 압축해 컨텍스트 폭발을 막는 층. 코어 src 또는 패키지 `ibl_actions.yaml`의 `postprocess` 블록으로 액션별 선언
- **현재 선언한 액션은 0개**(2026-06-27~): 압축이 구조화 통화 `items[]`를 문자열로 파괴하던 결함이 드러나, 검색·여행계가 전부 `items` + 사람용 `message`로 옮겨가며 compress가 폐지됐다. 엔진의 기계와 우회 플래그(`params._raw`)는 남아 있다
- 컨텍스트 폭발의 현행 대책은 압축이 아니라 **봉투 다이어트 + 자동 스필**(위 `/ibl/execute` 절)
- 구현: `backend/ibl/ibl_engine.py`의 `_postprocess()` → `_pp_compress()`

### IBL 액션 단일 진실 소스 (2026-05-28~)
- 어휘 소스는 소유권에 따라 둘이다: `data/ibl_nodes_src/` 7개 yaml(meta + 6개 노드)은 패키지와 무관한 코어 어휘, 설치 패키지의 `ibl_actions.yaml`은 그 능력과 함께 설치·제거되는 패키지 어휘다
- `python3 scripts/build_ibl_nodes.py`로 `data/ibl_nodes.yaml` 빌드 (명시적, 자동 등록 없음)
- 빌드는 **기본 묶음**(`installed/`)의 package fragment 를 합쳐 `ibl_nodes.yaml`·`tool.json`·fixture·문서 마커를 파생한다(선반 `not_installed/` 는 읽지 않는다, 2026-12-04 — 활성 여부는 사전집이 아니라 몸별 원장 `data/vocabulary/activation.json` 이 로드 시 prune 한다). 기본 묶음의 추가·정의 변경은 빌드가 필요하다. 선반에서 꺼내거나 파일로 들인 부품은 빌드 없이 부품 사전(`data/parts/.catalog.json`)으로 합쳐지고, 깨우기/잠재우기는 빌드 없이 원장+런타임 캐시만 바꾼다
- **병렬 자원 선언 검사** — 새 낱말이나 연산의 외부 읽기·쓰기를 추가하면 `.venv/bin/python3 scripts/check_resource_declarations.py`로 선언 누락을 점검한다. `--list`는 미선언 현황을 보여 준다. 핸들러가 실제로 어떤 파일·기기·저장소를 건드리는지 확인해 `read_resources`와 `write_resources`에 적는다. 연산마다 범위가 다르면 `ops.read_resources.<op>` 또는 `ops.write_resources.<op>`에 선언한다. [자원 선언](../guides/ibl_v2_adapter.md#자원-선언)
- **삼각 검증** (`--check`): src ↔ tool.json ↔ handler.py `_OP_DISPATCHERS` 3중 일치 AST 정확 비교
  - 등록: src.tool ↔ tool.json.name
  - op enum: src.ops.values 키 ↔ tool.json input_schema.properties.op.enum
  - default: src.ops.default ↔ tool.json input_schema.properties.op.default
  - dispatcher: src.ops.values 키 ↔ handler.py `_OP_DISPATCHERS[tool_name]` dict 키
- **이중 게이트**: pre-commit 훅(commit 시점) + 일일 건강 점검(하루 1회, `__static__:ibl_consistency` 식별자)
- **dispatcher 표준** (op 분기 패키지·액션 수는 아래 '물리적 구조'의 빌드 파생 수치; 일부 op 액션은 패키지 밖 backend-native): `_OP_DISPATCHERS = {tool_name: {op: handler_or_None}}` 모듈 레벨 dict 노출 의무

### 에이전트가 새 액션/op를 알게 되는 경로

실행 스키마와 에이전트의 IBL 교재는 다른 층이다.

- `description`과 `ops.values`: `ibl_access.render_action_line()`이 매 턴 카탈로그에 방출 — 기능의 존재와 op 의미
- `target_description`: UI/저술용 상세 산문. 현재 에이전트 카탈로그에는 직접 실리지 않는다
- `tool_json.input_schema`: 라우팅·검증·도구 스키마 파생용
- `data/ibl_param_shapes.json`: 실제 실행에서 관측한 인자 키. `scripts/ibl_param_sweep.py`가 생성하며 카탈로그의 `⟨인자: …⟩`가 된다
- `data/ibl_partners.json`: 실제 실행에서 관측한 **조합 파트너**(그 낱말 뒤에 실제로 이어진 낱말). `scripts/ibl_partner_sweep.py`가 생성하며 카탈로그의 `⟨동반: …⟩`가 된다(상위 2·최소 3회, 주간 재관측). 자기 자신으로 가는 `>>`는 동반이 아니라 접힐 자리라 싣지 않는다. 관측이 없어 안 붙은 줄은 '조합 불가'가 아니며, 그 규칙(items를 내는 액션은 `>> [table:*]`)은 범례가 한 번만 말한다

따라서 빌드·fixture 통과는 “실행 가능”, 카탈로그 노출은 “존재 인지”, param sweep은 “호출 모양 인지”, partner sweep은 “이웃 인지(조합 가능성)”를 각각 증명한다. `/packages/reload`는 로더가 읽는 `handler.py`만 다시 로드하며 하위 모듈·싱글턴 교체나 정본 변경의 봉인 세대 반영을 대신하지 않는다. 패키지·워커 구현의 변경은 모두 확정(`[self:patch]{op:"apply"}`) 뒤의 세대 교체로 운영에 오른다 — 재기동 없는 부분 게시 경로는 2026-12-03에 없앴다([한 길 설계](../../docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)).

## 물리적 구조 (주요 경로)

> 아래 마커 구간의 수치는 `scripts/build_ibl_nodes.py`가 재생성한다(손 수정 금지). 계수 기준=git 추적·test_* 제외.

<!-- IBL_STATS:START -->
- `backend/`: 서버 소스 코드 — **층=디렉토리**(2026-08-05 물리 이동). 의존은 아래→위 한 방향:
  `base`(126) → `datastore`(99) → `ibl`(134) → `cognition`(102) → `services`(119) → `surface`(107). `.py` 총 761개(test 제외).
  - ★**모듈 이름은 평면**(`import ibl_engine`) — `backend/boot_paths.py` 가 층 경로를 `sys.path` 에 얹는다.
  - 새 backend 모듈 = 층 폴더 바로 아래에 둔다. `scripts/check_backend_layers.py`가 실제 경로에서 소속을 파생하며 동명·중첩·잘못된 위치를 거절한다. 독립 스크립트는 맨 위에 `import boot_paths`.
  - 층 밖 공용: `backend/common/`(38) · `backend/providers/`(18, AI 프로바이더 스트리밍) · `backend/channels/`(4) · `backend/drivers/`(3)
- `data/`: 시스템 설정 및 데이터
- `data/packages/installed/tools/`: 기본 도구 패키지 (**45개** — op 분기 **28개**가 `_OP_DISPATCHERS` 표준)
- `data/packages/installed/extensions/`: 백엔드 코어 모듈 (**5개**)
- `data/api_registry.yaml`: 내부 API 연결 정의 45개. 공개 어휘는 코어·패키지의 `ibl_actions.yaml` 소스에서 빌드하며 API 연결 정의가 런타임에 액션을 추가하지 않는다.
- `data/scripts/`: **등록 스크립트**(`registry.yaml`과 .py·.wl·.sh·.js 파일). `[self:script]`는 등록 id로 호출한다. 주인의 로컬 턴에서는 미등록 .py·.wl도 path로 실행한다.
- `data/private_nouns.txt`: **개인 명사 관문 목록**(gitignore, 로컬 전용) — `scripts/check_private_nouns.py`(pre-commit, 모든 스테이지 파일)가 가족·개인 이름·목소리 키가 몸(코드·어휘·가이드·문서)에 박히는 것을 막는다. 한 줄=정규식, `allow: <glob>`=면제(저자 서명·연구 기록). 이름 자체가 저장소에 들어오지 않는 구조(2026-09-02)
- `data/instruments/`: standalone 앱 매니페스트 (어휘 없는 계기 — report·newspaper)
- `data/guides/`: 가이드 118개 (guide_db 등록 112). `codebase_map.md` 는 system_structure.md 에서 **자동 파생**이므로 직접 편집 금지
<!-- IBL_STATS:END -->
- `projects/`: 사용자 프로젝트 데이터 (24개 — 시스템 프로젝트 수동모드·앱모드 포함)
- `data/_backups/YYYY-MM-DD_<이름>/`: **일회성 백업의 유일한 주소**(2026-08-14 규약). 작업 폴더·`data/` 루트에 `*_backup*` 사본 금지. **git 추적 대상이 아니다** — 규약 정본 `README.md` 하나만 `!` 예외
- `scripts/`: 빌드/배포 스크립트 (`build_ibl_nodes.py` + `build_core_manifest.py`[표준 코어 매니페스트] + `build_dist_filter.py`[설치 파일 필터] + `build_body_bundle.py`[폰 번들] + `check_backend_layers.py`[층 가드] + `check_tracked_ignored.py`[추적∩무시=0] + `git-hooks/pre-commit`)
- `data/core_manifest.json`: 표준 코어 vs 사용자 경계의 단일 진실 (git 파생, 배포 동봉)

## 프롬프트 구조

### XML 태그 구조 (2026-01-20 통일, 2026-05-17 정리)
모든 프롬프트에서 AI의 정확한 파싱을 위해 XML 태그 사용:

**연상기억 (모든 인지 에이전트에 동등하게 주입)** — self-describing
- `<selected_action>` - 사용자가 마법책에서 고른 액션의 계약(고른 때만)
- `<memory_map>` · `<recalled_memory>` - 심층메모리의 지도와 이 질문에 맞춰 고른 기억
- `<episodic_memory>` - 관련 과거 요청의 발췌
- `<guide_map>` - 가이드 목차
- `<connected_limbs>` · `<decision_ledger>` - 손발 목록 · 결정 원장

(이전 `<ibl_nodes>` 외부 래퍼는 2026-05-17 제거 — 자식 태그가 self-describing이라 불필요)

**의식 에이전트 입력 블록 (`consciousness_agent._build_input`)**
- `<agent name="...">` - 이름 + `<role>` + `<notes>`
- `<world_pulse>` - 매시간 갱신되는 세계/사용자/시스템 상태
- `<history>` - 대화 히스토리 (`<turn index="..." role="...">`)
- `<recalled_memory>` - 이 질문에 맞춰 고른 심층기억 3건(가지 먼저 → 안 2 + 밖 1, `tree_recall`). `<memory_map>` 은 600자를 넘으면 최상위 가지만
- `<guide_map>` - 가이드 목차(주제 가지: 가이드 파일명). 가지는 가이드 등록부 `guide_db.json` 의 `topic` 이다
- `<user_message>` - 현재 사용자 메시지

**프래그먼트 (fragments/)**
- `<git_operations>` - Git 작업 가이드
- `12_ibl_only.md` - IBL 전체 교재(번역 명세 `ibl_translate.load_ibl_spec` 등). 실행자는 `12_ibl_compact.md`와 호출·반환 안내를 받는다. 의식은 같은 사전의 이름과 선택한 용도·op를 계획 단계의 `tool_context`에서 읽고, 감독 도구가 없으면 `build_planning_environment`가 이를 본문으로 조립한다. [역할별 교재](ibl.md#역할별-교재)

**히스토리 메시지 (providers/*.py)**
- `<user_message>` - 사용자 메시지
- `<assistant_message>` - AI 응답
- `<current_user_request>` - 현재 요청

**자동응답 V3 (auto_response.py - Tool Use 통합)**
- `<current_context>` - 현재 컨텍스트 (이웃 정보, 근무지침, 비즈니스 문서, 대화 기록)

---
*변경 이력은 `git log`와 [changelog.log](changelog.log)를 따른다.*

### 파일 듣기 (2026-09-10)

`sense:listen`의 path 입력과 analyze/inspect를 추가했다. 구현·모델 설정은 android 패키지의 android_audio*.py와 audio_models.yaml. 범위/비용/캐시/재개 계약은 [audio_listen](../guides/audio_listen.md), 설계는 [AUDIO_LISTEN_2026_09_10](../../docs/AUDIO_LISTEN_2026_09_10.md).

### 데스크탑 재기동 제어 (R1)

`backend/api.py` 직접 실행·Electron·start.sh·keeper 호환 입구는 백엔드 밖의
`restart_controller`로 합류한다. 워커 하나의 실행 접수와 실제 종료를 `runtime_work`로
관측하며 UNKNOWN이면 예정 재기동을 보류한다. `data/restart_control/`는 로컬 제어 상태이고
비밀 인증을 포함하므로 공유/커밋 대상이 아니다. 운영은 `.venv/bin/python3 backend/api.py
restart --wait`와 `status`, `shutdown --wait`를 사용한다. 수동 keeper 표식·포트 소탕은
필요 없다. 기존 승인 작업·취소·MCP 결과 회수는 drain 중에도 유지한다.
요청 뒤에 실행할 문맥을 보관할 때는 `runtime_work.outlive`로 실행이 끝날 때까지 임대를 쥔다.
비동기 작업은 `spawn_task`가 예약·반납을 맡는다. 상주 루프는 `resident()` 안에서 시작한다.
상주 실행 루프·진행률 모니터·AnyIO 풀의 대기 스레드는 미완료 작업으로 세지 않는다.
AnyIO는 각 함수 제출을 실제 종료까지 추적하고, 다른 루프로 보내는 도구 호출은
루프가 접수하기 전부터 예약한다. 브라우저 드라이버는 작업 카운터와 분리하되 프로세스
영수증을 남겨 재기동 때 회수한다. 자동 종료 타이머의 대기는 제외하고 실제 저장·종료는
finalizer로 보호한다. [상주 수명 분리와 검증](../../docs/RUNTIME_SERVICE_LIFETIME_2026_09_12.md).
도구 프로세스는 부모가 끝나도 발견한 자손이 살아 있는 동안 미완료로 센다. 예외는
`data/lifecycle_policy.yaml` 의 `adopted_daemons`(실행 파일 이름 + 연속 인자열)에 선언된 상주 데몬뿐이다 —
adb 서버·Gradle/Kotlin 빌드 데몬(2026-12-09)·Colima 가상머신의 Lima 상주(2026-12-25)처럼 도구가 부수적으로 띄우고 끝나지 않는 프로세스는 영수증(`processes/*.json`)의 `adopted` 로
옮겨 적혀 drain 대기와 재기동 정지 대상에서 빠진다(2026-10-11, 선언 밖 자손은 그대로 센다).
도구 프로세스 환경에는 `INDIEBIZ_TOOL_PROCESS` 표식이 실린다 — 부모가 관측 주기(0.2초) 안에 자식을 띄우고 끝나
트리에서 사라진 자손을 구성원 사망 때마다 이 표식으로 다시 찾는다(환경을 지운 자손은 찾지 못한다).
macOS의 PID 출생 신원은 NTP 보정 전 커널 값으로 비교한다. 시계 보정의 영향을 받는
`psutil.Process.create_time()` 표시값으로 사망을 판정하면 살아 있는 워커가 종료 대상에서
누락될 수 있다. [2026-09-12 장애와 재현](../../docs/RESTART_CLOCK_IDENTITY_2026_09_12.md).
정본 설계·장애 시험·복구 한계: [재기동 제어 §9](../../docs/RESTART_COORDINATION_DESIGN_2026_09_11.md).

**진입점 지도(R0 `6c07cdbc` · R1 `b32e563a`)**: `backend/api.py` 는 `__main__` 이면 관리 워커가 아닌 한 곧장
`restart_controller.main` 으로 넘어간다(`start | serve | restart | shutdown | status | wait`,
`--wait --request-id --force --drain-timeout`(기본 600초)). `start.sh` 는 `api.py start` 뒤 `api.py wait` 로
막고 EXIT 트랩에서 `shutdown --wait`; Electron `backend-process.js` 는 같은 명령으로 띄우고
`data/restart_control/state.json` 을 읽으며 의도적 종료를 `data/.intentional_shutdown` 에 남긴다;
`scripts/backend_keeper.sh` 는 `api.py serve` 를 exec 하는 호환 입구다 — 감시 루프·부팅 유예·`PAUSE_TTL` 은
은퇴했고 아무것도 이를 띄우지 않는다. 이미 돌던 옛 uvicorn·keeper 는 `runtime_legacy` 가 출생 신원 영수증으로
채택한 뒤 같은 drain 절차로 이관한다. 접수 차단은 `GET /runtime/status` · `POST /runtime/{drain|activate}`
(`api_runtime.py`, 로컬 소켓+`X-Runtime-Control` 비밀, forwarded 계열 헤더 거절)와 `RuntimeAdmission` ASGI
미들웨어가 집행한다(닫히면 503 `executed:false`; 제어·읽기·취소·steer·기존 작업의 MCP 재진입은 예외).
**관측 구분**: `/health` 의 `live_turns_observation=known|unknown`(R0) — unknown 은 '턴 없음'이 아니라
판정 불능이며 재기동 판정이 보류한다; `/runtime/status` 는 원장에 활성 에피소드가 있는데 등록된
실행 소유자가 없으면 UNKNOWN 이다. 프로그램 변경을 운영에 올리는 별도 경로(`red_apply`·수행자)는 없다(2026-12-03) —
에이전트가 정본에 확정한 변경도 아래의 평소 감시→봉인→교체로 오른다.
`quiescent_reload`·`reload_gate` 는 진단·호환 입구로만 남아 중단 권한이 없다(uvicorn `reload=False`).

### 봉인 세대 실행과 제어 기반 (2026-10-27, 2026-12-03 한 길 개정)

정본 설계: [자기수리 전체 구조 재설계](../../docs/SELF_REPAIR_SYSTEM_REDESIGN_2026_10_27.md)(세대·제어 기반) + [한 길 설계](../../docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)(쓰기 관문·턴 기록·확정). 워커는 가변 checkout 이
아니라 **봉인 세대**(`generation_store`, `data/restart_control/generations/<id>/`)에서 돈다. 세대 = 실행 입력
(backend/·scripts/·mcp_server.py·requirements*·data/packages/installed/·data/ibl_nodes_src/·data/ibl_nodes.yaml, 추적+
비무시 파일, 시험 파일 제외)의 사본 + `.venv` APFS 복제(clonefile, 바이트 독립) + 정본 데이터로 가는 링크 뷰
(data/ 의 나머지·frontend·.env 등; 패키지 안 `data/`·git 무시 항목은 링크). 파일은 읽기 전용으로 봉인되고 세대 ID 는
파일 지문+의존 환경 신원+프로토콜 판본이다(HEAD 가 같아도 dirty 가 다르면 다른 세대). 워커 환경:
`INDIEBIZ_CODE_ROOT`(세대)·`INDIEBIZ_SOURCE_ROOT`(정본)·`INDIEBIZ_BASE_PATH`(데이터)·`PYTHONPYCACHEPREFIX`(세대별 캐시).
`runtime_utils.get_code_root/get_source_root/get_installed_packages_root/get_vocabulary_path` 가 코드/정본/데이터를 가르고,
어휘·설치 패키지 읽기는 세대, 쓰기·git·파생물 재생성은 정본으로 간다.

제어자 흐름: ACTIVE 의 감시(`restart_candidates.Watcher`, 개발 모드)가 정본 변경을 2초 정착 뒤 봉인·구문검사해
`development_files` 요청을 내고, CHECKING→DRAINING→STOPPING→STARTING 이 그 후보를 띄운다. 교체 전 실패는
현역 유지+`failed_sources`(같은 입력 재시도 없음), 교체 후 실패(부팅·검증)는 직전 세대 복구(`rolled_back`),
크래시는 같은 세대 재기동. 배출 마감으로 미뤄진 교체(`deferred`, note `drain_deadline_or_unknown`)는 실패가 아니라 대기다 — 현역이 쥔 일이 끝나면 감시가 지금 정본으로 새 요청을 내어 이어 가고, 그 전에는 다시 배출하지 않는다(접수는 열려 있다).
**에이전트 턴의 변경(2026-12-03)**: 감시는 열린 턴이 확정하지 않은 봉인 경로 변경을 쥔 동안 후보 준비를 미루고
(`turn_changes.holding`), 후보를 봉인하기 직전에 워커가 죽은 턴의 미확정 변경을 턴 전 내용으로 되돌린다(`sweep_dead`).
턴이 `[self:patch]{op:"apply"}`로 확정한 변경은 그 턴 기록에 "교체를 기다린다"로 남고, 교체 뒤 ACTIVE 의 워커가
결말을 그 대화에 한 번 알린다(`swap_notice`: 올랐다 / 실패해 정본을 되돌렸다 / 바깥 변경이 섞여 사실만 알린다).
기다리는 경로는 세대에 실리는 것만이다(`swap_notice.carried` — 정본의 실행 입력 재고 또는 현역 세대에 든 경로). 시험 파일처럼
세대에 실리지 않는 경로만 확정한 턴은 기다리지 않고, 그런 경로를 기다리던 기록은 "교체 없음"(`not_needed`)으로 닫아 알린다.
확정 뒤에 정본에서 다시 바뀌어 그 뒤의 내용이 운영에 오른 경로는 "이후 변경에 덮임"(`superseded`)으로 닫아 알린다 — 확정한 바이트가
어느 세대에도 실리지 않으므로 기다리면 끝이 없다(2026-12-23).
반영을 싣는 별도 단계(`PUBLISHING`)·수행자·수리 root 원장은 없다.
명시적 콜드 시작은 새 제어자 신원과 `STARTING`·미정 세대를 한 번에 기록한 뒤 후보를 준비한다.
준비 중 제어자가 죽으면 같은 의도를 회수하며, 준비 실패는 `start_prepare_failed`로 끝나고 워커를 띄우지 않는다.
세대 정리는 활성·직전·대기 후보와 최근 3개를 남기며, 세대 안에 생긴 데이터 잔류는 정본으로 회수한다.

제어 기반(G6): `api.py start` 는 `control_launcher` 가 정본의 제어 파일(`control_base.CONTROL_FILES`)을
`data/restart_control/control_base/<id>/` 로 봉인·자기검사(별도 프로세스 import)한 뒤 그 사본의
`restart_controller.py` 를 실행한다. POSIX는 exec, Windows는 subprocess로 원래 인수·환경·
표준입출력을 넘기고 종료까지 기다린다(Node/Electron 파이프를 물린 CRT exec 오류 방지).
기반 밖 모듈은 현역 세대(없으면 정본)에서 읽는다(`install_support_path`).
제어 파일이 바뀌면 현역 제어자가 새 기반을 봉인·검증하고 `--takeover` 인계(토큰·상태 사본 `state.pre-<id>.json`)를
한다. 인수 실패는 이전 기반이 잠금을 되찾아 계속 소유하며 그 기반은 `current.json.failed` 에 남는다.
자동 워커 후보는 현재 제어자가 인수한 기반의 파일과 정본이 일치할 때만 게시한다. 승인 사본만 만들었거나
인계가 실패한 상태에서는 기다린다. 제어자·후보 감시·helper 전용 변경(`CONTROL_ONLY_FILES`)은 인계만 하고
워커를 교체하지 않으며, 공유 프로토콜·일반 워커 코드 변경은 인계 뒤 기존 정착·봉인·교체 절차를 따른다.
시험: `test_generation_store`·`test_restart_generations`·`test_one_path_writes`·`test_turn_changes`(단위),
`test_restart_generation_process`(실제 프로세스: 저장→교체, 부팅 실패→복구, 제어 기반 인계·인계 실패).


### 회원 앱 배관 (2026-09-14)

웹앱의 기본 표면은 자율주행(회원 전용 에이전트)·앱이며 내 파일은 앱의 보조 도구다. 회원 지원 기능은 기본 제공하고 주인 설정·시스템 AI는 제외한다. 정기보고의 회원용 작성 결과는 브라우저 저장 완료 뒤 내려받기를 제공한다. 제공 자료 기반 작성과 기존 주인용 자동 조사는 구별한다. 계약·검증: `docs/MEMBER_WEB_DEFAULTS_2026_09_14.md`.

backend/base/{principal,member_runtime}, cognition/{member_runner,member_session}, ibl/{member_profile,member_bridge},
surface/{api_member,member_shell}가 회원 경로다. helper/member*.go는 회원 모드, phone-companion/member는 Python 없는
Android 모듈이다. data/member_manifest.json은 어휘 빌드 파생물이다.
ibl/member_home 은 기기에 작업 폴더가 없는 회원(대화창 `/m/talk`)의 허브 쪽 자리다 — data/member_home/<회원 id>/ 의
files/(파일)와 memory.sqlite3(대화·지속 기억·턴 원장), 저장소 추적 제외. 대화창의 '내 파일'은 POST /m/talk/files·/m/talk/file.
member_policy.json의 일일·레벨별·전역 한도와 턴 토큰/모델 호출/봉투 수/시간 상한은 member_usage.json에 원자 예약한다.
정책·사용량·_member_tmp·member_imports는 개인 런타임 데이터로 Git에서 제외한다. 새 회원 키나 실제 공개 선택은
배포와 별도로 사용자가 발급/선택한다. 가입 UI·공개 Worker 라우팅은 이번 변경에 추가하지 않았다.
회원 대화창 `/m/talk`(2026-12-10)는 base/member_web_enrollment(기기 서명 열쇠 등록 요청·허락), surface/{api_member_talk,member_talk_page,member_device_auth},
services/member_talk(턴 접수·상태, RAM)와 frontend/surfaces/member/talk.*다. 같은 계약을 쓰는 AI 에이전트용 실행 파일이 ask-app/(Go, `indiebiz-ask` — 빌드 `ask-app/build.sh` → `ask-app/dist/`, 안내 `GET /m/ask`·내려받기 `GET /m/ask/app/<기기>`)이고, 턴이 회원 폴더에 놓은 파일은 접수 원장 `talk_receipts.files` 를 거쳐 상태 응답의 `files` 로 나간다. 등록 요청은 limb 원장의 `web_requests`(`kind`: `owner`=주인의 허락·`link`=같은 PC의 등록된 앱이 받는 잇기), 허락된 기기는 `member_pc`+`web.public_key`이고 그 뒤 이은 앱의 서명 열쇠는 같은 자격의 `web.more` 에 놓인다(`POST /m/talk/link`, 서명 확인 = `member_web_enrollment.verify_record`).
대화창 회원의 스크립트·Python 실행(2026-12-14)은 ibl/member_script(`script_ops.member_script` 에서만 진입 — `member_home.execute` 에 직접 보낸 script·shell 봉투는 거절)와
base/member_sandbox(호출마다 새 Linux 컨테이너, 이 Mac 은 `colima-indiebiz-office` 엔진 재사용)다. 공용 검토본 등록부는
`data/packages/installed/tools/system_essentials/member_scripts.json`(ID·파일명·본문/계약 SHA-256·허용 인자), 이미지 빌드는
`.venv/bin/python scripts/build_member_python.py`. 계약·한도·신뢰 경계의 정본은 `docs/MEMBER_TALK_SCRIPT.md`.

패키지·사전 파일의 변경도 같은 쓰기 관문과 턴 기록을 따른다(도구 패키지·어휘 원천은 봉인 세대의 원천이다).
재시작 대기 중 감독 작업대와 프로젝트 취소·중단은 유지한다.
상세 계약은 [재기동 설계의 문서앱 에피소드 수리](../../docs/RESTART_COORDINATION_DESIGN_2026_09_11.md#문서앱-에피소드-425142534257의-경계-수리)를 따른다.

### UI 국제화 (2026-10-01)

한국어 소스가 정본이고 번역은 빌드 산출물이다. `frontend/i18n/`: `languages.json`(언어 목록 — 한 줄 추가가 곧 언어 추가) · `translations.json`(번역 메모리 — 교정은 해당 레코드의 `text` 만) · 생성물 `catalog.json`·`remote.json`·`xray.json`(직접 편집 금지) · `runtime.mjs`. 번역 메모리와 생성물은 배포와 함께 버전 관리한다.

Vite `uiCatalogPlugin`(`frontend/scripts/ui-catalog.mjs`·`ui-compiler.mjs`)이 `npm run dev`/`build` 에서 React 표시 문구, 서버가 조립하는 원격 셸(`launcher_surface_remote.py`), X-Ray(`data/xray/index.html`), IBL 사전·계기 매니페스트의 표시 사본, 조종실 시스템 상태 문구를 수집한다. 새 문구의 번역은 `ui-translate.py` 가 `oneshot_ai_call(role="background")` 로 요청하므로 모델·키는 몸의 설정을 따른다. 런타임은 네트워크 번역을 하지 않고, 대화·파일명·입력값·프롬프트·API 응답·실행 계약은 번역 대상이 아니다. 미번역이 남으면 빌드는 종료 코드 1 로 실패하고 마지막 정상 산출물을 보존한다. 서버는 원문 지문이 일치하는 생성물만 내주며 아니면 한국어 셸로 폴백한다 — **원격 셸 Python 을 고치면 frontend 빌드도 함께 돌려야 한다.**

검사: `node --test scripts/ui-i18n.test.mjs` · `node scripts/ui-source-check.mjs` · `npx tsc -p tsconfig.app.json` · `scripts/ui-server-check.py` · `scripts/ui-browser-check.py`(실제 빌드 산출물, API 데이터는 합성). 정적 검사는 등록 문구의 미번역 0 을 보장할 뿐 모든 동적 UI 의 등록을 증명하지 않는다. 계약 전문: `frontend/i18n/README.md`.

### 회귀 시험 실행 (2026-10-04)

일상 회귀는 병렬(pytest-xdist)로 돌고, 전체 재생이 필요한 고비용 검사는 `system` 표지로 분리돼 있다. 변경한 파일에서 관련 시험을 고르는 선택기는 `scripts/select_tests.py`. 시험은 런타임 저장소·스필 루트를 워커 단위 임시 경로로 격리하며, 시험이 추적 파일이나 실제 저장소에 쓰면 세션 관문이 실패시킨다. 규약 정본: `docs/REGRESSION_TESTING.md`.

**에이전트 작업 기록**은 재기동을 넘어 보존된다. 종료 후 보존 만료와 미접수를 구분하며, 다른 작업 종류의 보존 정책과 혼동하지 않는다. [접수증 수명·조회 계약](ibl.md#작업-접수증과-대기--긴-작업의-공통-관찰제어-2026-10-05-설치-목록-③).

### 기기 작업 전달과 재기동

손발·폰의 접속/등록·폴·진행·결과 회신은 재기동 드레인에서 유지하고 새 실행 접수는 닫는다.
`phone_jobs`는 SQLite 원장(`data/phone_jobs.db`, 테스트는 `INDIEBIZ_RUNTIME_STATE_DIR`)에
접수·전달·완료·회수·취소·만료를 보존한다. 미전달 10분 만료, 완료 기록 7일 보존이며
전달한 명령은 재기동 뒤 자동 재실행하지 않는다. 실행 불명과 늦은 결과 수신을 구분한다.
새 Go 헬퍼는 호스트 로컬 수신/결과 기록으로 중복 실행을 막고 확인까지 결과를 재전송하며,
macOS의 작업 실행 중에만 유휴 잠자기를 막는다. 구형 USB 바이너리는 교체해야 적용된다.
사용법과 경로는 [손발 가이드](../guides/guest_helper.md)의 긴 명령 절을 따른다.

Electron 소스 실행의 `npm run electron:preview`는 `vite build` 뒤 `electron . --preview`로 빌드된 화면을 연다. 메인·보조·통화·원격 화면은 같은 renderer 모드 판정을 쓰고, 소스의 Python·runtime·data 경로는 저장소를 유지한다. 개발 서버 실행은 `npm run electron:dev`, 패키징 앱은 번들 화면과 배포 런타임을 사용한다.
