---
title: 스케줄러 가이드
scope: 정기 작업 스케줄, 트리거 엔진, 워크플로우, 캘린더 연동
owner_code: scheduler.py, trigger_engine.py, workflow_engine.py, workflow_contract.py, calendar_actions.py, calendar_manager.py
last_updated: 2026-12-16
see_also: [architecture.md, communication.md, memory.md]
---

# 스케줄러 사용 가이드

> **2026-05-27 라운드 2 통합 (이력)**: 아래 옛 도구명이 op 분기 IBL 액션으로 통합됐다(본문은 새 형식으로 갱신 완료):
> - `list_switches` / `run_switch` → `[self:switch]{op: "list"}` / `[self:switch]{op: "run", switch_id: ...}`
> - `list_triggers` / `create_trigger` / `enable_trigger` / `disable_trigger` 등 9종 → `[self:trigger]{op: "list|get|create|update|delete|enable|disable|status|history"}`
> - `list_workflows` / `save_workflow` / `get_workflow` 등 → `[self:workflow]{op: "list|get|save|delete|run"}`
> - `delegate_project` → `[others:delegate]{scope: "cross"}` (mode×scope 분기)
> op 어휘는 `data/ibl_nodes_src/self.yaml`/`others.yaml` 의 `ops:`/params 참조.

> **⚠️ 2026-06-04 trigger 생성 인터페이스 정리**: `[self:trigger]{op: "create"}`는 이제 `name`(트리거 이름) + `pipeline`(실행할 IBL 코드) 필수, schedule 타입이면 **표준 cron 문자열을 그대로** 받는다(`trigger_engine._cron_to_config`가 내부에서 calendar config로 해소). 예: `[self:trigger]{op: "create", name: "아침기온", type: "schedule", cron: "0 9 * * *", pipeline: "[sense:weather]{city:\"청주\"}"}`. cron 지원: 매일(`m h * * *`)·매주(`m h * * 요일`)·매월(`m h 일 * *`)·N시간 간격(`0 */N * * *`); 미지원 패턴은 명확한 에러 후 `config:{repeat,time,weekdays,...}` 직접 지정. get/update/delete 등은 `id`로 지정.

## 개요
사용자의 일정, 기념일, 반복 작업을 스케줄러에 등록하고 관리하는 도구입니다.
스케줄러는 백그라운드에서 동작하며, 에이전트 없이 지정된 시간에 자동으로 작업을 실행합니다.

**아키텍처**: `scheduler.py`는 하위 호환 래퍼이며, 모든 실제 로직은 `CalendarManager`(`calendar_manager.py`)에서 처리됩니다. 데이터 저장소는 `data/calendar_events.json`(Single Source of Truth)입니다.

**예약 실행의 대화 기록**: 시스템 AI로 위임한 예약 요청은 `agent_report`로 저장되며, 기본 제목은 후속 보고문이 아닌 작업의 `original_request`로 채운다. 이미 있는 제목은 보존한다. 새 대화를 반복 요청할 때 실제 사용자 발화가 없는 빈 세션은 재사용하고, 사용 이력이 있는 대화는 분리한다. [대화 세션 계약](../../docs/CONVERSATION_SESSIONS_2026_10_15.md).

## 핵심 규칙

### 1. 사용자 의도 파악
사용자가 일정이나 알림을 언급하면 적절한 스케줄 등록을 제안하세요:
- "내일 3시에 회의가 있어" → none 타입(1회), 알림 등록 제안
- "매주 월요일마다 보고서 만들어줘" → weekly 타입, 스위치 실행 등록 제안
- "결혼기념일이 5월 15일이야" → yearly 타입, 알림 등록
- "매일 아침 8시에 뉴스 정리해줘" → daily 타입, 스위치 실행 등록 제안
- "매월 1일에 월간 리포트 생성해줘" → monthly 타입, 스위치 실행 등록 제안

### 2. 반복 유형 (repeat)

| repeat | 설명 | 필수 파라미터 |
|--------|------|--------------|
| `daily` | 매일 지정 시간 | time |
| `weekly` | 매주 지정 요일+시간 | time, weekdays |
| `monthly` | 매월 지정일+시간 | time, date (일자 추출) |
| `yearly` | 매년 지정 월/일+시간 (기념일) | time, month, day |
| `none` | 1회 실행 후 자동 비활성화 | time, date |
| `interval` | N시간 간격 반복 | time (첫 실행), interval_hours |

**주의**: 1회성 스케줄의 repeat 값은 `"none"`입니다 (`"once"`가 아님 — 트리거 `config` 에 `once` 를 쓰면 `none` 으로 정규화되고, 알 수 없는 repeat 은 거절된다).

**첫 발화 규칙 (2026-09-02 54회차 F54-2)**: 반복형(daily/weekly/monthly/yearly)을 **오늘 예정 시각이 이미 지난 뒤에 등록**하면 오늘은 돌지 않고 다음 예정 시각에 처음 돈다. 따라잡기(latest-only catch-up)는 등록 **전**의 결번(그 분에 백엔드가 죽어 있던 날)에만 적용된다 — 판정 근거는 이벤트의 `created_at`. 1회성(`none`, 명시 date)은 예정 시각이 지나 있으면 다음 틱에 만회한다. `[self:schedule]` 의 날짜 없는 `at:"HH:MM"` 이 이미 지난 시각이면 등록 자체가 정직 거절된다.

**실행 이벤트의 `do`**: `[self:manage_events]{op:"create", do:"<IBL 문장>"}` 는 `action: run_pipeline` + `action_params.pipeline` 으로 저장되고, 호출한 프로젝트(`owner_project_id`)에서 발화한다. 등록되지 않은 액션 이름(`launch_x` 등)은 create 에서 거절되고, `run_now` 는 실행 이벤트가 아니거나 액션이 미등록이면 "즉시 실행 시작" 대신 사유를 돌려준다.

**예약 원문의 직접 실행(2026-10-24)**: 지연·특정 시각·반복 예약의 `run_pipeline`은 예정 시각에
기존 예약 실행기로 바로 진입한다. 시스템 AI/프로젝트 창 열기·WS 연결·모델의 재해석을 기다리지 않는다.
소유 프로젝트 경로·agent_id·판본·inputs와 `origin:scheduler` 신원을 유지한다. 코드 안의 결과 검증과
실행 영수증·실패·resume 정보는 기존 실행기가 보존하며, 실패·응답 불명확·알림 실패를 이유로
다른 통로에서 변경을 다시 실행하지 않는다. 실행 후 기존 알림·트리거 이력을 남긴다.
예약 접수는 업무 완료가 아니며 필요한 실제 상태 확인과 assert를 예약 코드에 포함한다.
새 판단이 필요한 작업은 예약 문장 안에서 명시적으로 위임한다. 실행 시작 뒤의 기기·네트워크
처리시간과 OS 스케줄링 지연까지 없애는 실시간 보장은 아니다.

**동시 발화**: 같은 분에 due 인 작업은 전부 각자 스레드에서 돈다(설정 저장은 잠금 + 스레드별 임시 파일 — 54회차 B54-4 전엔 하나만 돌았다).

**대화 없는 프로젝트 간 위임(2026-09-16)**: `run_pipeline`은 소유 에이전트 유무와 관계없이 저장된 IBL을 직접 실행한다. 이때 `[others:delegate]{scope:"cross"}`는 시스템 작업 DB에 새 부모 작업을 만들고 프로젝트의 자식 작업을 연결한다. 접수 뒤 부모는 대기 상태이며, 기존 결과 회수·시스템 AI 보고 경로가 완료한다. 알림의 **스케줄 위임 접수**와 실제 재조사 완료를 구분한다. 트리거의 성공 이력은 파이프라인의 위임 접수 성공이고, 위임 결과는 부모 작업·시스템 AI 대화에서 확인한다. 발송 실패는 부모를 종료하며, 각 발화의 신원·위임 플래그는 실행 후 복원한다. 같은 프로젝트 위임은 기존 프로젝트 DB 경로를 유지한다. 포식기억 주간 재조사도 이 계약을 따른다. **정기 실행의 신원(2026-10-04)**: 소유 에이전트 없는 정기 실행은 `agent_id=system_ai` 에 실행마다 고유 `task_id`(`task_schedule_…`)를 갖는다. 빈 task_id 는 당시 수리 그랜트(2026-12-03에 없앤 구조)의 신원 유실 폴백을 열어 시스템 AI 수리 중에 무관한 정기 작업이 수리 사본 안에서 돌았다(뉴스 작업 FileNotFoundError). 스케줄 위임의 부모 작업도 이 task_id 를 그대로 쓴다. 같은 날 실행 소유권 개정으로 ID 없는 발급과 agent 이름만의 권한 조회도 차단했다.

**깨우기 전 변화 관문(2026-10-01)**: 정기 위임이 "달라진 것이 있으면 반영"하는 일이면, 달라졌는지를 에이전트에게 묻지 말고 문장이 먼저 잰다 — `[self:script]{op:"run", id:"폴더변화", args:{path, commit:false}}` 의 `count` 가 0 이면 위임하지 않고, 있으면 그 목록을 메시지에 실어 위임하며 받는 쪽이 끝에 `op:"ack"` 로 확인한다(예: 저장 함수 `프로젝트재조사`). 받는 쪽이 "이런 변화는 앞으로 알릴 필요 없다"고 판단하면 그 폴더의 `.watchignore` 에 glob 을 적는다 — 같은 판단을 매번 되풀이하지 않게 판단을 데이터로 남기는 자리다. 스크립트를 부르는 트리거는 **소유 프로젝트 안에서 등록**해야 한다(`project_id` 가 실리지 않으면 발화 때 "활성 프로젝트 경로" 관문에 걸린다 — update 로는 못 붙인다). 위임 문구에 세션 리셋 낱말이 들어가도 리셋되지 않는다(`[task:…]`·긴 지시문은 리셋 판정에서 제외).

**재기동 중 보류(2026-09-11 R1)**: 발화(`calendar_manager._execute_task`)는 `runtime_work.tracked("schedule", defer=True)` 로 재기동 제어자의 실작업으로 등록된다 — 접수가 닫힌(drain 중) 틱에는 실행하지 않고 `last_run` 도 찍지 않아 다음 틱(60초)에 다시 시도한다. 스케줄러 루프 자체는 작업이 아니다.

**실행·평가 경계**: 소유 에이전트 없는 `run_pipeline`은 IBL을 직접 실행하므로 그 자체에 인지 평가를 붙이지 않는다. 소유자 대화 실행이나 위임으로 인지 경로에 진입한 턴은 채팅과 같은 기준을 쓴다. 의식 규정이 없는 EXECUTE에는 중간 감독·최종 평가·자기반성을 추가하지 않으며 최종 판정은 NULL이다. 같은 요청을 반복 예약해도 THINK로 분류되면 의식이 매번 새로 규정한다. 독립 검토가 필요하면 예약 요청에 명시한다. 의식이 검토를 선택한 턴에서 평가자는 사용자 목표와 최종 결과를 한 번 대조한다. 직접 실행·위임 접수·위임 결과·평가 완료를 서로 구분한다.

**시스템 AI 예약 위임의 세션**: 예약 문장이 `[others:delegate]{scope:"system"}`으로 맡긴 새 작업은 시스템 AI의 **가장 최근에 생성한 세션**에서 실행·기록하고 그 세션의 대화 맥락을 읽는다. 예약 응답이 갱신하는 수정 시각은 선택 기준으로 쓰지 않는다. 새 세션이 없을 때만 ‘기존 대화’를 사용한다. 선택은 작업 ID에 영속 보존하며, 후속 결과·재기동 후 재개는 그 사이 새 세션이 생겨도 원래 세션으로 돌아온다. 선택한 세션에서 다른 턴이 실행 중이면 대기한다. 앱메이커·리허설 대화는 선택 대상이 아니다. 과거 기록을 옮기지는 않는다.

**원격 실행을 예약할 때**: 예약에 저장할 IBL 원문에는 판본을 명시한다. 그 안에서 등록 PC·폰에 `op:ibl`로 보내는 `code`의 판본은 전송할 때 허브가 고정하므로 내부 헤더는 생략할 수 있다. 긴 기기 작업은 접수증을 받아 같은 작업의 상태·결과를 회수한다. 스케줄 발화, 기기 접수, 실제 출력 완료는 다른 사건이며 응답 지연만으로 새 실행을 예약하지 않는다. 폰 영상·음성은 장치의 권한·준비·실제 출력 상태를 확인한다. [원격폰](../guides/remote_phone.md) · [미디어 세션](../guides/media_session.md).

### 3. 요일 코드 (weekdays)
weekly 타입에서 사용합니다. 리스트로 여러 요일 지정 가능:
- 0 = 월요일
- 1 = 화요일
- 2 = 수요일
- 3 = 목요일
- 4 = 금요일
- 5 = 토요일
- 6 = 일요일

예: 월/수/금 → `[0, 2, 4]`

### 4. 이벤트 타입 (event_type)

CalendarManager는 실행 가능한 스케줄뿐 아니라 순수 캘린더 이벤트도 관리합니다:

| event_type | 설명 |
|------------|------|
| `anniversary` | 기념일 |
| `birthday` | 생일 |
| `appointment` | 약속 |
| `reminder` | 리마인더 |
| `schedule` | 스케줄 작업 (실행 목적) |
| `other` | 기타 |

- `action` 필드가 있으면 실행 가능한 이벤트 (스케줄러가 자동 실행)
- `action`이 null이면 순수 캘린더 이벤트 (정보 기록만)

### 5. 액션 유형 (action)

#### run_pipeline - IBL 코드 직접 실행 (가장 유연)
저장한 IBL 코드를 실행합니다. 파이프라인이 부르는 낱말을 이 몸에서 쓸 수 없으면 예약 목록에 `paused: true`와 `missing_actions`가 표시되고 즉시 실행도 누락된 낱말을 알려 줍니다. **내 어휘**에서 필요한 묶음을 설치하거나 다시 켜면 다음 실행 시각부터 원래 일정에 따라 실행할 수 있습니다. [부품과 활성 선택](packages.md#기본판과-몸에-들인-부품)

action_params:
```json
{
  "pipeline": "[limbs:youtube]{op: 'play', query: '아이유 밤편지'}"
}
```

파이프라인 연산자도 지원:
```json
{
  "pipeline": "[sense:search]{query: 'AI 뉴스'} >> [self:write]{path: 'news.md'}"
}
```

#### run_switch - 스위치 실행
등록된 스위치를 자동으로 실행합니다. 정기 보고서, 데이터 수집 등에 적합합니다.

action_params:
```json
{
  "switch_id": "스위치_ID"
}
```

**중요**: run_switch를 등록하기 전에 반드시 `[self:switch]{op: "list"}`로 사용 가능한 스위치 목록을 확인하세요.

#### send_notification - 알림 전송
사용자에게 알림을 보냅니다. 기념일, 약속, 리마인더에 적합합니다.

action_params:
```json
{
  "title": "알림 제목",
  "message": "알림 내용",
  "type": "info"  // info, success, warning 중 선택
}
```

#### run_workflow - 워크플로우 실행
저장된 워크플로우를 실행합니다.

action_params:
```json
{
  "workflow_id": "워크플로우_ID",
  "params": {"city": "청주"}
}
```

**인자(params)**: 스케줄러 액션은 `action_params.params`를 저장 함수의 입력으로 그대로 넘긴다(`calendar_actions._action_run_workflow` → `execute_workflow(..., params=…)`). 새 `edition:2` 함수의 정의 머리와 직접 호출에서 쓰는 인자 이름을 그대로 사용한다. 옛 workflow의 `params_required`·`params_default`도 호환 어댑터가 유지한다.

- 새 함수의 인자 유무·기본값은 `describe:["fn:이름"]`으로 본다. 옛 저장본은 `[self:workflow]{op:"list"}`의 `params_required`·`params_default`를 본다.
- 필수 인자를 비워 두면 실행 시각에 **인자 누락으로 정직 거절**된다. 예약 시각에는 물어볼 사람이 없으므로 스케줄을 만들 때 값을 확정한다.
- 정의의 기본값보다 `action_params.params`가 우선한다.
- 값이 매번 달라져야 하면(어제 날짜 등) 워크플로우 대신 `do` 자리에 문장을 직접 적는다 — `action_params.params` 는 등록 시점에 얼어붙은 상수다.

수리 전엔 이 자리가 `workflow_id` 만 읽어, 인자를 요구하는 워크플로우를 스케줄에 걸면 실행 시점에 반드시 실패했다. 무회귀는 `backend/test_workflow_params.py` W15.

#### 저장 함수(워크플로우)
새 정의는 `[def:이름]($인자,$선택=기본){...}`로 명시하고 `#!ibl edition=2`와 함께 저장한다. 스케줄러는 같은 인자 이름을 `action_params.params`로 넘긴다.
- **반환값**: `return`이 있으면 즉시 반환하고, 없으면 마지막 문장 값이 결과다. Unit과 null은 다르다.
- **재귀 금지**: 직접·간접 재귀는 거절된다. 반복은 `[repeat:횟수] { ... }`, `[repeat:while 조건] { ... }`, `[repeat:until 조건] { ... }` 또는 `[table:each]`다.
- 명세 정본은 ibl.md '관용구와 저장', 작성 예제는 `data/guides/ibl_composition.md`다.

#### run_goal - 목표 반복 실행 (Phase 26)
Goal의 every/schedule 설정에 의해 트리거됩니다. CalendarManager가 주기에 맞춰 goal의 다음 라운드를 실행합니다.

action_params:
```json
{
  "goal_id": "목표_ID"
}
```

- 종료된 목표(achieved, expired, limit_reached, cancelled)는 자동 스킵 및 비활성화
- `add_goal_schedule()` 메서드로 Goal의 every_frequency/schedule_at을 캘린더 이벤트로 자동 등록
- `remove_goal_schedule()` 메서드로 Goal 관련 스케줄 이벤트 일괄 제거

#### test - 테스트
개발/테스트 용도. action_params 불필요.

## 사용 예시

### 기념일 등록
```json
{
  "action": "add",
  "name": "결혼기념일 알림",
  "description": "결혼기념일을 축하합니다!",
  "time": "09:00",
  "repeat": "yearly",
  "month": 5,
  "day": 15,
  "task_action": "send_notification",
  "action_params": {
    "title": "결혼기념일",
    "message": "오늘은 결혼기념일입니다! 특별한 하루 보내세요.",
    "type": "info"
  }
}
```

### 매주 월/수/금 스위치 실행
```json
{
  "action": "add",
  "name": "주간 뉴스 브리핑",
  "description": "매주 월/수/금 아침에 뉴스를 정리합니다",
  "time": "08:00",
  "repeat": "weekly",
  "weekdays": [0, 2, 4],
  "task_action": "run_switch",
  "action_params": {
    "switch_id": "switch_xxx"
  }
}
```

### 1회성 약속 알림
```json
{
  "action": "add",
  "name": "치과 예약 알림",
  "description": "오후 2시 치과 예약",
  "time": "13:00",
  "repeat": "none",
  "date": "2026-02-15",
  "task_action": "send_notification",
  "action_params": {
    "title": "치과 예약",
    "message": "오늘 오후 2시에 치과 예약이 있습니다.",
    "type": "warning"
  }
}
```

### 매일 반복
```json
{
  "action": "add",
  "name": "일일 보고서",
  "description": "매일 저녁 업무 보고서 생성",
  "time": "18:00",
  "repeat": "daily",
  "task_action": "run_switch",
  "action_params": {
    "switch_id": "switch_xxx"
  }
}
```

### 매월 반복
```json
{
  "action": "add",
  "name": "월간 리포트",
  "description": "매월 1일 월간 리포트 생성",
  "time": "09:00",
  "repeat": "monthly",
  "date": "2026-01-01",
  "task_action": "run_switch",
  "action_params": {
    "switch_id": "switch_xxx"
  }
}
```

monthly 타입은 date 필드의 day 값을 매월 반복일로 사용합니다. 위 예시에서 date가 `2026-01-01`이면 매월 1일에 실행됩니다.

### 간격 반복
```json
{
  "action": "add",
  "name": "서버 상태 체크",
  "description": "3시간마다 서버 상태 확인",
  "time": "00:00",
  "repeat": "interval",
  "interval_hours": 3,
  "task_action": "run_switch",
  "action_params": {
    "switch_id": "switch_xxx"
  }
}
```

## 작업 흐름

1. 사용자가 일정/반복 작업을 요청
2. 필요시 `[self:switch]{op: "list"}`로 사용 가능한 스위치 확인
3. `[self:manage_events]{op: "list"}`로 기존 스케줄 확인
4. `[self:manage_events]{op: "create", ...}`로 새 스케줄 등록
5. 등록 결과를 사용자에게 안내

## 주의사항
- 시간은 반드시 HH:MM 형식 (24시간제)
- date는 YYYY-MM-DD 형식
- none 타입은 실행 후 자동 비활성화됨
- run_switch 등록 전에 해당 스위치가 존재하는지 확인 필수
- 사용자가 명시적으로 요청하지 않은 스케줄은 등록하지 마세요
- 스케줄 삭제/수정 시에는 먼저 list로 task_id를 확인하세요
- 꺼진(`enabled:false`) 반복 일정은 달력에 그리지 않는다. 실행이 끝나 꺼진 1회 일정은 그 날짜에 남는다(2026-12-10). 원격 런처의 스케줄 목록에서 **📅 달력으로 보기**로 일정 앱을 연다
- 정기·위임 실행이 읽는 [단서기억](memory.md#업무-사이에-이어지는-단서기억)은 공유 단서와, 모든 사건의 생성자·실행자·작업 종류·작업 번호·위임 사슬이 이 작업과 일치하는 낱장뿐이다(2026-12-16). 같은 일을 새 작업 번호로 다시 등록하면 앞 작업에서 배운 비공개 단서는 이어지지 않는다

## "N분 후에 실행" 패턴

**manage_events의 `run_now`는 예약 시간을 무시하고 즉시 실행합니다.** 시간 지연 실행이 목적이면 `run_now`를 호출하면 안 됩니다.

올바른 워크플로우:
1. `[self:time]`으로 현재 시각 확인
2. 현재 시각 + N분 계산
3. `manage_events` `create`로 미래 시각에 `repeat: "none"` 이벤트 등록
4. 사용자에게 "HH:MM에 실행 예약했습니다" 안내
5. **여기서 끝.** 스케줄러가 지정 시각에 자동 실행함.

일회성 작업에 새 스위치를 만들지 마세요. `switches.json`을 직접 읽거나 쓰지 마세요.

---

## API 레퍼런스

모든 API는 `/scheduler` 프리픽스를 사용합니다. 내부적으로 CalendarManager에 위임됩니다.

### 스케줄러 제어

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/scheduler/status` | 스케줄러 상태 (running, task_count, available_actions) |
| POST | `/scheduler/start` | 스케줄러 시작 |
| POST | `/scheduler/stop` | 스케줄러 중지 |
| GET | `/scheduler/actions` | 사용 가능한 액션 목록 |

### 작업(Task) 관리

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/scheduler/tasks` | 실행 가능한 작업 목록 (action이 있는 이벤트만) |
| POST | `/scheduler/tasks` | 작업 추가 |
| PUT | `/scheduler/tasks/{task_id}` | 작업 수정 |
| DELETE | `/scheduler/tasks/{task_id}` | 작업 삭제 |
| POST | `/scheduler/tasks/{task_id}/toggle` | 작업 활성화/비활성화 토글 |
| POST | `/scheduler/tasks/{task_id}/run` | 작업 즉시 실행 |

### 캘린더 API

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/scheduler/calendar/events` | 캘린더 이벤트 전체 목록 (year, month 필터 가능) |
| GET | `/scheduler/calendar/events/by-agent` | 특정 에이전트의 스케줄 조회 (project_id, agent_id 파라미터) |
| GET | `/scheduler/calendar/view` | 캘린더 HTML 생성 후 브라우저에서 열기 (year, month 파라미터) |

### Goal 관리 API (Phase 26)

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/scheduler/goals` | Goal 목록 조회 (status, project_id 필터) |
| GET | `/scheduler/goals/{goal_id}` | Goal 상세 조회 (rounds, progress 포함) |
| POST | `/scheduler/goals/approve` | Goal 승인 및 활성화 (project_id, goal_id 필요) |
| POST | `/scheduler/goals/{goal_id}/kill` | Goal 중단 (project_id 파라미터) |

---

## 에이전트 소유 스케줄 (Phase 27)

모든 스케줄 이벤트에는 소유자(owner)가 있습니다. 스케줄은 중앙 큐가 아니라 **에이전트에게 속합니다**.

### 소유자 필드

| 필드 | 설명 | 예시 |
|------|------|------|
| `owner_project_id` | 소유 프로젝트 ID | `"투자"`, `"__system_ai__"` |
| `owner_agent_id` | 소유 에이전트 ID | `"researcher"`, `"system_ai"` |

### 에이전트별 스케줄 조회

```
GET /scheduler/calendar/events/by-agent?project_id=투자&agent_id=researcher
```

### 크로스 위임

다른 에이전트의 스케줄로 등록하여 시간 기반으로 일을 맡김:

```
[self:schedule]{at: "09:00",
  target_project_id: "투자", target_agent_id: "analyst",
  pipeline: "[sense:search]{query: '오늘 뉴스'}"}
```

- `target_project_id`/`target_agent_id` 지정 시 해당 에이전트가 owner
- 미지정 시 호출한 에이전트 자신이 owner (셀프 스케줄)

---

## 멀티에이전트 작업계획서

작업계획서는 자연어로 작성하고, 기존 위임 도구(`[others:delegate]`, `[others:delegate]{scope: "cross"}`)를 순차/병렬로 조합하여 실행합니다.

작성 방법은 가이드 파일 참조: `work_plan_writing.md` (guide_db.json에서 "작업계획서"로 검색)

---

## 어휘 주의 (현행 규약)

- **문장 자리의 이름은 `do`** (2026-08-15 통일): `trigger.pipeline`·`workflow.steps`·`schedule.pipeline`·`manage_events.event_action`·`delegate.steps` 가 전부 `do` 별칭을 흡수했다(핸들러 읽기키·저장 데이터 불변 — 기존 스케줄 무손상).
- **반복·조건 달성형 요구("매일 아침 확인", "조건 충족까지")는 스케줄이 아니라 `[goal: "..."]{every, max_rounds, success_condition, strategy}` 블록이 정본** — 작성 전 `read_guide` 로 goal 가이드를 읽을 것(`max_rounds`/`max_cost` 필수 안전장치).
- 정기보고 '작성'은 본질이 LLM 글쓰기라 `[others:delegate]{scope:"system"}` 위임 유지.

---
*변경 이력은 `git log`와 [changelog.log](changelog.log)를 따른다.*
