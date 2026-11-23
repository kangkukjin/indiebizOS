# 트리거·스위치 가이드

`[self:trigger]` · `[self:switch]` 두 단일 액션으로 자동 실행 작업을 등록·관리한다. 둘 다 "조건 충족 시 IBL 문장 실행"이라는 점은 같지만 **트리거는 push (외부 조건)**, **스위치는 pull (사용자 또는 다른 트리거가 호출)** 이다.

`[self:schedule]` (지연·1회·반복 예약) · `[self:manage_events]` (캘린더 이벤트, `do` 로 실행 이벤트)는 별도 액션 — 규약은 `scheduler_guide.md`. 세 어휘의 공통 규칙은 아래 "발화 규칙" 절.

---

## 핵심 구분: 트리거 vs 스위치

| | 트리거 | 스위치 |
|---|---|---|
| 실행 시점 | 조건(시간·메시지·웹훅·파일) 충족 시 자동 | 사용자 또는 트리거가 명시적으로 호출 |
| 등록 단위 | 조건 + do(문장) 묶음 | 이름이 붙은 문장 (재사용용) |
| 비유 | 알람·자동응답 | 매크로·단축키 |
| 예 | "매일 8시 뉴스 요약" | "오늘 일정 정리해서 메일" 스위치 |

조합 패턴: 자주 쓰는 작업을 **워크플로우**(`[self:workflow]{op:"save"}`)나 스위치로 등록 → 그것을 부르는 **트리거**를 별도로 등록. 트리거 안에서 직접 문장을 적어도 되지만, 분리하면 수동 실행도 가능해진다.

---

## `[self:trigger]{op}` — 9 op

| op | 필수 | 선택 | 설명 |
|---|---|---|---|
| `list` | (없음) | `type` (필터) | 등록된 모든 트리거 — items 통화(`>> [table:filter]` 가능), `runnable`/`problem` 동반 |
| `detail` | `id` | — | 트리거 상세(저장된 do 원문 포함) |
| `create` | `name`, `do` | `cron` 또는 `config`, `enabled`, `type`, `inputs` | 새 트리거 |
| `update` | `id` | `cron`/`config`/`do`/`enabled`/`name`/`inputs` | 필드 수정 (캘린더 이벤트도 따라온다) |
| `delete` | `id` | — | 영구 삭제 (캘린더 이벤트도 삭제) |
| `enable` / `disable` | `id` | — | 켜기 / 끄기 (조건 충족해도 실행 안 됨) |
| `status` | (없음) | — | 시스템 전체 상태 (폴러·스케줄러·자동응답) |
| `history` | (없음) | `id`, `limit` | 실행 이력 — 행마다 `time`·`success`·`error`·`count`·`result_summary` |

### 시각 지정 — cron 이 정본

| 뜻 | cron | 해소 |
|---|---|---|
| 매일 09:00 | `0 9 * * *` | daily 09:00 |
| 평일 09:00 | `0 9 * * 1-5` (또는 `mon-fri`) | weekly 월~금 |
| 월·수·금 18:30 | `30 18 * * 1,3,5` | weekly |
| 토·일 10:00 | `0 10 * * 6,0` (cron 요일 0=일) | weekly |
| 매월 1일 00:30 | `30 0 1 * *` | monthly |
| 매년 6월 15일 09:00 | `0 9 15 6 *` | yearly |
| 2시간마다 | `0 */2 * * *` | interval 2h — **분은 0 만**(`30 */2` 는 거절: 간격 반복엔 분 자리가 없다) |
| 매시 정각 | `0 * * * *` | interval 1h |

지원하지 않는 것(정직 거절): 매분 `* * * * *`·`*/N` 분(→ `[self:schedule]{seconds|minutes}`), 일+요일 동시 지정.

`config` 를 직접 쓸 수도 있다 — 입구가 정규화·검증한다: `repeat` ∈ `daily/weekly/monthly/yearly/none/interval`(`once` 는 `none` 으로), `weekdays` 는 `0=월..6=일`(`mon..sun` 도 됨), 1회는 `none` + `date`, `interval` 은 `interval_hours` 필수, `time` 은 `HH:MM`. 검수(dry-run)도 같은 파서로 cron/config 를 먼저 판정한다.

### `type` 4종

| type | 발화 조건 | 지정 |
|---|---|---|
| `schedule` | 시간·반복 | `cron` 또는 `config` |
| `channel` | 외부 메시지 수신 (Gmail·Nostr 등) | `config:{channel, from, keyword, subject_contains …}` — channel_poller 규칙 |
| `webhook` | 외부 HTTP 호출 | (stub) |
| `file` | 파일 변경 감지 | (stub) |

> `webhook` / `file`은 아직 stub 상태(인터페이스만 존재). 실용 발화는 `schedule`·`channel` 두 가지.

---

## 발화 규칙 (trigger · schedule · manage_events 공통 — 2026-09-02 54회차)

1. **등록한 프로젝트에서 돈다.** 트리거·스케줄·실행 이벤트는 등록 시 프로젝트를 싣고, 발화가 그 프로젝트 경로에서 실행된다 — `do` 안에 `project_id` 를 손으로 쓸 필요가 없다. (시스템 AI 가 자기 자리에서 등록한 것은 시스템 AI 의 것.)
2. **`do`는 원문이고 외부 값은 `inputs`로 보존한다.** 일반 문자열 속 `$변수`는 등록할 때 자동 치환되지 않는다. 등록 시점 값을 고정하려면 `inputs:{가격:$가격}`과 `do:"return $가격"`처럼 연결한다. 발화 시점의 값이 필요하면 조회를 do 안에 넣는다. 현재 문맥에서 저장한 원문은 판본 2로 고정된다.
3. **반복형은 오늘 예정 시각이 지났으면 내일부터.** "매일 9시"를 15시에 등록하면 15시에 돌지 않고 내일 9시에 처음 돈다. 따라잡기는 등록 전의 결번(그 분에 몸이 죽어 있던 날)에만. 1회 예약(`[self:schedule]{at}`)의 지난 시각은 등록 거절.
4. **결과는 알림함으로.** 발화 성공·실패 모두 알림(`스케줄 실행 완료/실패`, `예약 실행 완료/실패`)이 온다. 소유 에이전트 유무와 무관하게 저장 IBL·입력·실행 신원을 실행기에 직접 전달하며 창이나 AI 재해석을 요구하지 않는다. 알림 실패는 재실행 사유가 아니다.
5. **이력은 통화다.** `$이력=[self:trigger]{op:"history",id:$id}; $이력.items >> [table:filter]{where:($r)=>$r.success == false} >> [table:select]{columns:["time","error"]}`. 트리거 레코드의 `run_count`·`last_run`·`last_success` 도 발화마다 갱신된다.
6. **같은 분에 여러 건이 due 여도 전부 돈다.**
7. 여러 줄 원문은 삼중 따옴표를 쓴다. each는 문자열 do가 아닌 코드 블록이며, 본문에서는 `$it.title`처럼 값을 직접 읽는다. 문자열이 필요한 자리에서만 `f"${값}"`으로 보간한다.

---

## `[self:switch]{op}` — 2 op

| op | 필수 | 결과 |
|---|---|---|
| `list` | (없음) | 등록된 모든 스위치 (활성/비활성·타입·이름) |
| `run` | `switch_id` | 즉시 실행 (예약 무시) |

> 스위치 **등록**은 IBL 액션이 아니라 DB(`data/switches.json`) 직접 편집 또는 런처 UI를 통한다 — [[architecture_ibl_action_criteria]]의 모드 3(IBL 없음, 어드민 영역).

---

## 표준 워크플로우

정기 정보 감시를 설정하기 전에 어떤 **결정**을 바꿀지, 그 판단을 바꿀 **지표나 사건**은 무엇인지, 관측되면 취할 **행동**을 적는다. 세 가지가 정해지지 않았으면 필요할 때 한 번 조회한다. 사라지기 쉬운 공지나 변화 자체가 중요한 지표는 감시에 적합하다. 자료실에 원문이 보존된 호출은 그 사본과 관측 시각을 사용한다.

### 1) 매일 정해진 시간에 작업 실행 (가장 흔한 패턴)

```
[self:trigger]{op:"create", name:"morning_news", cron:"0 8 * * *",
  do:"$r = [sense:search]{source: 'gnews', query: 'AI'}; $d = [table:document]{items:$r.items, format:'markdown', title:'오늘의 AI 뉴스'}; return [others:channel_send]{channel_type:'email', to:'나', subject:'오늘의 AI 뉴스', body:$d.markdown}"}
```

### 2) 평일만, 특정 요일만

```
cron:"0 9 * * 1-5"        # 평일 09:00
cron:"0 10 * * 6,0"       # 토·일 10:00
```

### 3) 매월 N일 / 매년

```
cron:"30 0 1 * *"         # 매월 1일 00:30
cron:"0 9 15 6 *"         # 매년 6월 15일 09:00
```

### 4) N시간마다

```
cron:"0 */6 * * *"        # 6시간마다 (분은 0 만)
```

### 5) 한 번만 (특정 날짜) — 트리거 대신 `[self:schedule]`

<!-- example:trigger_delay -->
```ibl
#!ibl edition=2
[self:schedule]{minutes:10,do:"[self:notify_user]{message:'예약 확인'}"}
```

특정 날짜는 `date`·`time`을 지정하며 지난 시각은 거절한다.

### 6) 채널 메시지 수신 → 자동 응답

```
[self:trigger]{op:"create", name:"gmail_alert_keyword", type:"channel",
  config:{channel:"gmail", subject_contains:"긴급"},
  do:"[self:notify_user]{message: '긴급 메일 도착'}"}
```

### 7) 워크플로우·스위치를 부르는 트리거

<!-- example:trigger_workflow -->
```ibl
#!ibl edition=2
[self:workflow]{op:"save",code:"[def:아침브리핑](){return [self:time]{}}"}
[self:trigger]{op:"create",name:"morning_routine",cron:"30 7 * * *",
  do:"[self:workflow]{op:'run',workflow_id:'아침브리핑'}"}
[self:trigger]{op:"create",name:"switch_call",cron:"30 7 * * *",
  do:"[self:switch]{op:'run',switch_id:'daily_briefing'}"}
```

`daily_briefing`은 실제 등록된 스위치 ID로 교체한다. 함수 예제의 본문은 현재 시각을 반환하며,
실제 브리핑 절차는 별도로 작성·검증한 뒤 저장한다.

---

## 운영 패턴

### 등록 → 확인 → 수정 → 비활성/삭제

<!-- example:trigger_lifecycle -->
```ibl
#!ibl edition=2
$t=[self:trigger]{op:"create",name:"morning_news",cron:"0 8 * * *",
  do:"[self:notify_user]{message:$알림}",inputs:{알림:"아침 확인"}}
[self:trigger]{op:"detail",id:$t.trigger.id}
$목록=[self:trigger]{op:"list"}
$목록.items >> [table:filter]{where:($r)=>$r.enabled == true}
  >> [table:select]{columns:["name","last_run","run_count"]}
$이력=[self:trigger]{op:"history",id:$t.trigger.id,limit:10}
$이력.items >> [table:filter]{where:($r)=>$r.success == false}
[self:trigger]{op:"update",id:$t.trigger.id,cron:"0 9 * * *"}
[self:trigger]{op:"disable",id:$t.trigger.id}
```

다시 켜기는 `op:"enable"`, 영구 삭제는 `op:"delete"`로 같은 ID를 전달한다.

### 시스템 헬스 점검

```
[self:trigger]{op:"status"}
# poller(channel) / scheduler(calendar) / auto_response 모듈 상태 확인
```

`history`가 자주 실패면 do 안의 액션이 깨졌을 가능성 — `list` 의 `runnable:false`/`problem`(어휘 은퇴 pre-flight)과 교차 점검.

---

## 디자인 원칙

1. **do 는 가능한 한 짧게.** 한 트리거가 5단계 이상이면 워크플로우로 빼고 트리거는 호출만.
2. **이름은 의도가 보이게.** `trg_xyz` 같은 자동 ID보다 `morning_news`, `weekend_summary` 같은 의도형.
3. **schedule trigger는 calendar_manager에 자동 동기화.** 트리거를 만들면 캘린더 이벤트(`[IBL] 이름`)도 생기고 update/enable/disable/delete 가 따라온다. `[self:manage_events]{op:"list"}`로 확인 가능.
4. **channel trigger는 channel_poller 폴러에 등록.** 폴러가 안 돌면 발화 안 함. status로 확인.
5. **테스트는 `[self:schedule]{seconds}` 나 직접 호출로.** 같은 문장을 먼저 직접 실행해 결과부터 검증하고, 잠깐 뒤 발화는 `seconds`/`minutes` 지연으로.

---

## 자주 하는 실수

- **do 없이 create**: 에러. do 는 필수.
- **옛 `config` 형태(1회를 once 로, 요일을 이름으로)**: 입구가 정규화하지만, cron 이 더 짧고 검수도 본다.
- **분 단위 반복을 트리거로**: 거절. 1회 지연은 `[self:schedule]{seconds|minutes}`를 쓴다. 현재 repeat은 대기 주기를 받지 않으며 지원되지 않는 주기 예약을 반복문으로 가장하지 않는다.
- **이름 충돌**: create 시 같은 이름이면 새 id 가 발급되어 중복 등록됨. list로 확인 후 등록.
- **disable과 delete 혼동**: 일시 정지는 disable, 영구 제거는 delete.
- **스위치를 IBL로 만들려는 시도**: 스위치 등록은 IBL 액션 없음. switches.json 직접 편집.

## 관련

- [[architecture_ibl_action_criteria]] — 모드 3(IBL 없음, 어드민) — 스위치 등록이 여기 해당
- `scheduler_guide.md` — 캘린더/스케줄 규약(repeat 표·요일 코드·첫 발화 규칙)

## 실측 기록 (자동 누적)

> 실행 에이전트가 턴 종료 후 덧붙인다.
- 2026-09-09 실측: `[self:trigger]{op:"disable"}`는 미러 캘린더 이벤트(`[IBL] <name>`)의 `enabled`도 함께 false로 내린다 — 재조회로 확인. 가이드는 update·delete 의 이벤트 동기화만 적고 enable/disable 은 언급이 없다.


## 관련 어휘 동작 확인

시간 config 정규화는 schedule에만 적용한다. schedule을 다른 타입으로 바꾸면 이전 캘린더 타이머를 제거한다. 채널 발화도 등록 프로젝트를 사용하고 실행·구문 실패를 이력에 남긴다. subject_contains는 제목에만 적용한다. history의 limit:0은 빈 목록이다.

예약은 등록·발화·check 가 같은 반복 규칙을 쓴다(cron 도 같은 검사 — `0 9 31 2 *`·`0 25 * * *` 는 등록 전에 거절). monthly의 day(1..31), yearly의 month/day 또는 date를 지정한다. 실행 예약은 반복이어도 `time`이 필요하다(interval 은 첫 실행 시각). 해당 월에 없는 날짜(2월 30일·평년 2월 29일)는 건너뛰며, 등록 응답의 `notice`가 그 사실을 말한다. "강의 전날"·"지난달 말일"처럼 날짜를 계산해 등록할 때는 `date_add(<날짜>, -1)`·`month_end(<날짜>)`로 구한다. 지연 예약은 event_id로 삭제·비활성화하면 발화하지 않는다. 같은 실패는 처음 알린 뒤 하루 단위 누적 횟수로 요약하고, 다른 실패나 회복은 즉시 알린다.

`table:since` 기준선은 문장 전체가 완전하게 성공한 뒤 확정한다. 뒤의 전달이 실패하면 다음 실행에서도 신규 행을 다시 받는다. 전달 후 프로세스가 중단되면 중복 전달될 수 있으므로 외부 수신처가 중복 방지 키를 지원하면 함께 사용한다. 첫 입력이 0행이어도 최초 기준선은 남는다.
