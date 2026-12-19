# 긴 작업 접수증과 대기 — `[self:task]` (2026-10-05)

긴 작업(위임·script 백그라운드·guestpc 명령·신문 발행·강의 렌더·노트북 색인·시트 엔진 작업)은 **접수증** 하나를 즉시 돌려준다.
접수는 완료가 아니다. 접수증의 `task_ref` 를 `[self:task]` 에 넘겨 상태를 읽거나 끝날 때까지 기다린다. 명세는 `ibl.md` '작업 접수증과 대기'.

## 모양
- 접수증: `{success, accepted: true, task_ref: {kind, task_id[, owner]}, state: queued|running, accepted_at, …}`
- 투영(**항상 같은 칸**): `{task_ref, state, terminal, timed_out, result, failure, progress, accepted_at, elapsed_s}` — `result` 는 `succeeded` 일 때만 값(아니면 null), `failure` 는 작업의 실패 사유(아니면 null). `error` 칸은 없다 — 읽으면 검사에서 거절된다. 선택 칸(`raw`·`note`)은 `get($r,"note")`.
- **접수 기준 시계**: `accepted_at`(접수 시각)·`elapsed_s`(접수부터 지금까지, 끝난 작업은 종료까지의 초 — 종류가 시각을 모르면 null). `wait` 의 `timeout` 은 그 호출이 기다린 시간일 뿐이다.
  "접수 후 N초 안에 끝났는가"는 `$r.elapsed_s` 로 판정한다 — 접수와 대기를 다른 프로그램에 두면 그 사이 시간이 `timeout` 에 잡히지 않는다(한 프로그램에 두면 생기지 않는다).
- 한 턴에서 위임하고 같은 턴에서 `wait` 로 결과를 읽었으면 그 결과가 전부다 — 뒤따르는 완료 보고로 새 턴이 열리지 않는다. 읽지 않고 턴을 끝낸 위임만 보고가 새 턴으로 도착한다.
- 상태: `queued · running · waiting_children · cancel_requested · succeeded · failed · cancelled · interrupted · unknown`

같은 백엔드에서 주인의 물음 답변·과제 실행자 위임·상주 PC 결과·IBL 작업이 확정되면 관련 대기자가 상태를 다시 확인한다.
셸 프로세스는 작업자가 종료를 알릴 때까지 제한 시간 안에서 기다릴 수 있다. 통지가 닿지 않으면 기존 확인 주기를 쓴다.
이 변화는 대기 시간 상한, 실패 판정, 승인 권한을 바꾸지 않는다.

## 사람에게 묻기

`[self:ask_user]`의 `question` 접수증은 owner까지 그대로 넘긴다. `wait`에 `suspend:true`를 주면 기본 timeout은 0초다. 대기 중 다른 화면에서 답해도 같은 실행이 이어진다. `status`의 running은 답변 대기, succeeded는 답변 완료, cancelled는 취소·거절, failed와 failure "expired"는 기한 만료다. [예문](ibl_composition_tools.md)을 참고한다.

## 쓰는 법
```
$job = [self:script]{op: "run", id: "나레이션생성", args: {lecture_id: "x"}, background: true}
$r = [self:task]{op: "wait", ref: $job.task_ref, timeout: 120}       # 끝나면 $r.result, 초과면 $r.timed_out == true(값 — 프로그램은 계속된다)
$r.result                                                            # 다음 낱말에 값으로 잇는다
```
- `status` 는 즉시 한 번 읽는다 — 실패한 작업도 **값**으로 답한다(`state: "failed"`, `failure`). 모르는 작업(`unknown`)만 호출 실패.
- `wait` 는 유한(기본 60초·상한 240초). 세 갈래: 성공 → `result` · **시간 초과 → 값**(`timed_out: true`, 같은 ref 로 다시 `wait`) ·
  작업이 실패·취소·유실로 끝남 → 이 호출이 실패(`[catch]` 의 `$error.details.state`·`.failure`·`.task_ref` 로 사정을 읽는다).
```
[def:관찰]($접수, $초) {                                              # 여러 작업 중 안 끝난 것·실패한 것을 갈라 보고할 때
  [try] {
    $r = [self:task]{op: "wait", ref: $접수.task_ref, timeout: $초}
    [if:$r.timed_out] { return {상태: "진행 중", task_ref: $r.task_ref} }
    return {상태: "완료", result: $r.result}
  }
  [catch] { return {상태: "오류", state: $error.details.state, 사유: $error.details.failure} }
}
```
- **작업을 시작한 프로그램이 뒤에서 실패했을 때**: 시작 낱말을 다시 부르면 작업이 중복된다. 실패 응답의 `result_ref.completed_calls[i].input_args`
  (시작 호출의 접수증 참조)를 다음 프로그램의 `inputs` 로 넘겨 **관찰부터** 이어간다. 길어질 일은 "시작만 하고 접수증을 반환하는 프로그램"과
  "접수증을 받아 기다리는 프로그램"으로 나누면 이 문제가 생기지 않는다.
- `cancel` 은 확인된 사실만 말한다 — **`state` 로 읽는다**. `cancelled`(멈춘 것을 확인) · `cancel_requested`(요청만 남음 — 같은 ref 로 `status`/`wait`) ·
  **이미 끝난 작업은 값**(그 종료 투영 그대로: `succeeded` 면 `result` 도 있다. 늦어서 취소하려는 순간 끝나 있는 것은 실패가 아니다) ·
  살아 있는데 취소를 지원하지 않는 종류(렌더·노트북)만 거절(`[catch]` 의 `$error.details.state` = 현재 상태).
  지원: `script`(러너가 스크립트와 그 자손을 끝내고 `cancelled` 기록, 보통 1~2초)·`guestpc`(아직 안 가져간 명령)·`delegation`(개별 작업의 실행 종료 확인)·`ibl_run`(보존된 프로그램).
```
$c = [self:task]{op: "cancel", ref: $job.task_ref}                     # 기다리다 늦은 일을 멈출 때
[if:$c.state == "succeeded"] { return {상태: "완료", result: $c.result} }   # 그 사이 끝났다 — 결과를 쓴다
return {상태: $c.state}                                                # cancelled | cancel_requested (| failed·interrupted)
```
- `unknown` 은 "이 몸이 모르는 작업"(유실·재기동·이미 회수됨·잠든 패키지)이지 실패가 아니다 — 새 작업을 다시 시작할지는 작업의 성격으로 판단.
- 같은 명령을 **다시 보내지 말 것** — 접수증이 있으면 그 ref 로 기다린다(이중 실행 방지). 목표(`self:goal`)는 다른 수명이라 이 낱말로 읽지 않는다.

## 새 긴 작업을 만들 때
- 시작 낱말은 `task_receipts.receipt(kind, task_id, state=..., ...)` 를 돌려준다(옛 키는 호환으로 함께 실어도 됨).
- 어댑터 `task_status(ref) -> task_receipts.view(...)` 를 그 패키지 모듈에 두고, `ibl_actions.yaml` 최상위 `task_kinds: {kind: "모듈:함수"}` 로 선언한다.
  취소를 지원하면 `<함수>_cancel`(끝난 작업이면 현재 투영을 그대로 돌려준다 — 등록부가 값으로 답한다). 상태 번역은 **한 벌 어휘**로만(밖의 값은 등록부가 unknown 으로 거절한다).

## HTTP 연결을 넘는 대기와 승인

현재 IBL에서 `[self:task]{op:"wait",ref:$job.task_ref,suspend:true}`는 기본 timeout 0으로
상태를 보고, 아직 실행 중이면 프로그램을 `suspended`로 보존한다. 반환된 `resume`과
`task_ref(kind:ibl_run)`를 유지한다. 주인 실행은 백엔드가 자식 종료를 관측하면 같은
원장으로 재개한다. 재기동해도 대기 기록이 남는다. 회원·손님 실행은 인증된 명시 resume을 사용한다.
승인 대기는 자동으로 승인하지 않는다. 화면은 호출별로 승인을 받고 같은 resume으로 이어간다.
완료 영수증이 있는 위임·쓰기는 반복하지 않으며, 응답 불명의 외부 효과는 재실행하지 않는다.
`catch`·`finally`는 승인/작업 대기 자체에서 실행되지 않고 이후 실제 완료·실패·취소에서 실행된다.

위임 완료 보고는 부모의 기존 delegation_context에 보존하고 처리 또는 명시 회수 뒤 확인한다.
부모가 동작 중이면 보고를 연기하며, 메모리 큐를 잃어도 미회수 보고를 다시 가져온다.
처리 중 프로세스가 죽으면 재전달될 수 있다. 원격 효과에 보편적인 exactly-once를 약속하지 않는다.
취소는 상주 에이전트 전체를 정지하지 않는다. 자식 작업을 취소하려면 그 자식의 접수증으로
별도 요청한다. 실행기가 실제로 종료를 확인하기 전에는 `cancel_requested`다.


## IBL의 다음 호출 인자·순수 함수 본문 변경

실행 중인 `ibl_run`의 `status.progress`는 `root_task`, `plan_hash`, `boundaries`,
`requests`를 제공한다. boundary의 `node_id`, `revision`, `next_ordinal`을 그대로 사용한다.
지원 대상이 없으면 boundaries는 빈 목록이다. 시작한 호출을 바꾸거나 재실행하지 않는다.
각 경계의 `input_contract`는 인자 형식·기본값 계약이다. `input_state: unresolved_until_boundary`와
`expected_args_hash: null`은 실제 입력이 아직 해소되지 않았다는 뜻이다. status는 미래 표현식을
실행하거나 현재 비밀 값을 노출하지 않는다. 원래 프로그램의 기대 입력을 확인할 수 없으면 조향을 보류한다.
읽기·순수 호출과 **자원 선언이 있는 아직 시작하지 않은 쓰기**를 지원한다.
병렬·each가 없는 순차 계획의 쓰기는 `resource_policy:declared`로 표시한다. 변경 전후
선언된 읽기/쓰기 자원을 모두 확인할 수 있으면 경로·수신자 등의 대상 인자도 바꿀 수 있다.
병렬·each를 포함한 계획의 쓰기는 `resource_policy:admitted`이며 현재 분기와 모든 상위
병렬 분기에 이미 확보된 같은 접근 방식의 자원 안에서 대상을 바꿀 수 있다.
병렬 입장이 없는 순차 each는 선언 자원을 확인하여 새 대상으로 바꿀 수 있다.
자원 신원이 미상인 변경은 적용하지 않는다. 대상 변경은 효과 원장의 자원 해소도 통과해야 하며,
저장 위치가 정책에 따라 달라질 수 있는 파일명 단독 출력은 변경 근거로 삼지 않는다. 부품의 기존 권한·원문 판본 검사는 새 대상에도
유지한다. 새 대상의 기대 판본이 필요한 부품은 해당 인자도 정확히 제공해야 한다.
모든 쓰기에 새로운 원문 판본 조건을 만들어 주는 계약은 아니다.
병렬과 `table:each`도 읽기/순수/쓰기 효과가 알려지고 쓰기 자원이 선언된 범위에서 지원한다.
공유 함수·람다와 반복 항목의 같은 코드 위치는 아래의 실행 `scope`로 구별한다. 병렬 진입의
기존 자원 충돌 검사를 통과해야 하며, 조향 후에도 확인된 분기별 접근 범위를 유지한다.
효과 미상·쓰기 자원 선언 누락·동적 의존 부품·실행 중인 호출은 조향하지 않는다.
순수 이름 함수의 다음 호출 본문 변경은 아래 별도 계약으로 지원한다.
대상 변경은 해당 호출 인자에만 적용한다. 다른 호출의 경로를 자동 수정하거나 기존 대상의
완료된 쓰기를 되돌리지 않는다. 실제 새 쓰기 자원이 기존 원장의 읽기 재사용 무효화를 결정한다.

조향 후 정의를 수정하려면 실행이 종료된 뒤 기존 `repair`의 check/plan_hash 경로를 사용한다.
효과 의존성과 완료 의무를 유지하는 수정만 가능하다. 검사 결과의 `inherited_controls`는
계승할 request_id와 기존 call_id, mode를 보여 준다. `reuse_receipt`는 완료된 읽기·쓰기의
적용 인자를 원래 호출 ID로 복원하여 영수증을 재사용한다. `recompute_pure`는 기존 의존성
분석으로 입력·조건·호출 신원이 보존된 순수 어댑터/함수를 적용 인자·본문으로 다시 계산한다. 결과 캐시나
외부 효과 영수증을 만드는 것은 아니다. 원래 조향의 `applied`·call_ref 이력은 유지한다.
반환 불명 효과는 `EFFECT_UNCERTAIN`, 순수 계산의 계승 근거가 없거나 입력·조건·호출 위치가
달라진 수정은 `REPAIR_UNSUPPORTED`로 검사에서 거절한다. 오래된 기록에 순수 계산 근거가
없어도 같은 정의의 일반 resume는 유지하며, 확인된 새 실행 경계에서 계승 근거를 기록한다.
수리 검사 뒤 적용 기록이 바뀌면 plan_hash가 무효가 된다. 이 repair 경로는 종료된 실행에만 적용한다.

`[self:task]{op:"steer",ref:$ref,request_id:"고유 요청 ID",message:$json}`의 message는
다음 필드가 있는 JSON 문자열이다. boundary에 `scope`가 있으면 그 필드도 필수로 복사한다. 기대 인자는 파이프 주입/별칭 정규화 뒤의 값이다.
Python 연결에서는 `ibl_v2_ir.digest(expected_args)`로 동일 값 지문을 만든다.

```json
{"root_task":"status에서 받은 값","plan_hash":"status에서 받은 값",
 "node_id":"boundary의 값","revision":"boundary의 값","ordinal":1,
 "expected_args_hash":"기대 인자의 digest","changes":{"변경할인자":"새 값"}}
```

`delivery:accepted`는 접수만 뜻한다. 적용 후 `status.progress.requests`의 state는
`applied`, 입력/판본 불일치·취소·미도달이면 `not_applied`와 reason이다.
같은 request_id와 같은 요청은 기존 상태를 반환하고 다른 요청의 재사용은 거절한다.
`status.result`와 대기·완료·취소의 뜻은 기존 접수증 계약을 유지한다.

쓰기 조향의 `applied`는 **인자 적용**이다. 외부 효과의 성공이나 취소를 뜻하지 않는다.
요청에 연결된 기존 원장 호출은 `call_ref`로 표시하고 `effect_state`를 구분한다:
`not_started`(효과 시작 기록 없음/승인 대기), `returned`(값 영수증이 반환됨),
`unknown`(시작 기록은 있으나 결과·효과를 확정할 수 없음).
`returned`도 목표 달성 판정은 아니다. 취소 뒤 늦은 반환의 영수증도 보존한다.
완료 효과는 같은 영수증으로 재사용하고 효과 불명 쓰기는 재전송하지 않는다.
기존 호출 순번에 새 request_id를 붙여 이미 시작한 쓰기를 다시 조향할 수 없다.

### 실행 중인 함수·병렬 가지·반복 행을 보고 고치기

주인의 IBL 실행 접수증 하나로 지역 함수·저장 관용구의 **호출 한 번**, `&`의 **가지 하나**,
`[table:each]` map의 **행 하나**를 고른다. 같은 함수를 부른 두 가지나 중첩 반복도 따로 선택한다.
사람은 조종실 물음함의 ‘실행 중인 작업’에서 같은 일을 할 수 있다.

1. `[self:task]{op:"status",ref:$ref}`의 `progress.parts.joins`에서 열린 묶음을 고른다.
   `kind`는 function·branch·row, `parents`는 바깥에서 안쪽 순서의 부모 part_id 목록이다.
   `view:{join_id:"…"}`의 `progress.rows.items`에서 part_id·revision·execution을 받는다.
   같은 이름·입력이라도 주소가 다르다. 화면 순번을 주소로 쓰지 않는다.
2. `view:{part_id:"…",include:["inputs","original","sources","candidates"]}`로 `progress.part`를 본다.
   `item`은 함수 인자, 가지의 코드·위치 또는 반복 입력이다. 자료는 이미 기록된 호출 영수증에서 읽는다.
   `options`에 지금 가능한 행동이 있다. `hold`는 결과 전달, `hold:next_boundary`는 다음 조향 가능 호출 전 보류다.
3. `steer`의 message로 `{"protocol":"ibl-part/1","op":"hold","part_id":"…","revision":"…"}`를 보낸다.
   기본값 `at:"join"`은 함수가 호출자에게 반환하거나 행·가지가 목록에 들어가는 지점에서 기다린다.
   진행 중인 조회는 마치며, 이미 끝난 가지도 묶음이 열려 있으면 고를 수 있다.
   결과가 넘어갔으면 `already_consumed`다. 부모와 자식, 같은 범위의 미적용 호출 조향은 겹쳐 받지 않는다.
4. 원안이 준비되면 같은 protocol·part_id와 최신 revision으로 `op:"propose"`를 보낸다.
   아래 표의 대상별 입력 중 하나를 사용한다. 응답의 `checks`는 확인한 범위다.
   `source: unverified`는 새 원천 근거가 없다는 뜻이다.
5. `op:"resolve"`에 `choice:"candidate"`와 `candidate_ref`, 또는 `choice:"original"`을 보낸다.
   매 명령에 새 request_id와 최신 `part.revision`을 쓰며 같은 요청을 재전송할 때만 ID를 재사용한다.

| 보류한 지점 | 후보 입력 |
|---|---|
| 반환·합류 | `body`는 `$original`·`$item`·`$index`만 쓰는 순수 본문이다. 예를 들어 `return $original+2`로 계산한다. `value`는 고친 값이다. 원안의 칸 이름과 종류, 입력에서 온 글자 식별 칸을 지킨다. null 칸은 채울 수 있다. 필수 완료 조건이 있는 함수는 선택한 값과 실제 원천 근거를 함께 검사한다. 아래의 `source_ref`도 쓸 수 있다. |
| `target.control:"arguments"` | `original`은 아직 시작하지 않은 호출의 실제 인자다. `changes:{n:20}`처럼 바꿀 인자를 준다. 재개 때 호출 좌표·계약·입력과 모든 상위 병렬 자원 범위를 다시 확인한다. |
| `target.control:"definition"` | `definition:"return $n*3"`처럼 그 순수 함수의 인자만 쓰는 본문을 준다. 이 호출 한 번에만 적용하고 저장 정의는 유지한다. |

다음 호출을 바꾸려면 3에서 `at:"next_boundary"`를 지정한다. 진행 중인 호출이나 복원하는 영수증은
건드리지 않는다. 선택한 부분의 순차 경로에서 기존 호출 조향이 지원하는 읽기·순수 호출 앞에서 양보한다.
중첩 병렬 묶음 안의 호출을 바꾸려면 해당 가지·행을 직접 고른다. 해당 호출이 없으면 반환 지점에서 기다린다.
`target`이 있을 때만 changes·definition을 쓴다. 지원하지 않는 호출이나 남은 절차 전체를 건너뛰지 않는다.

독립된 병렬 가지는 계속 배정한다. 순차 실행에서 내부 호출이 양보하면 뒤 항목은 재개 뒤 시작한다.
결정 없이 경계에 닿으면 `PART_PENDING`과 `waiting.parts`로 멈추고 결정 뒤 같은 원장에서 자동 재개한다.
보류 중인 묶음의 다른 행·가지도 반환 보류할 수 있다. 완료한 외부 호출은 영수증으로 복원하며 순수 계산은 다시 할 수 있다.
부품의 완료 조건은 채택한 반환값으로, 최종 조건은 원래 프로그램의 결과로 따로 검사한다.

읽기·순수 계산·모델 호출로 이루어진 부분만 지원한다. 쓰기가 든 본문, 정리 구간, `flat_map`·`effect`의
행은 내놓지 않는다. 한 번의 모델 호출 안에 든 여러 항목은 나눌 수 없다. 실패는 기존 보고를 따른다.

### 작업에 필요한 감각 선택

주인의 활성 AI 턴에서 의식·실행자가 바뀌면 행동을 조절할 전제를 고른다. 사용자에게 목록을 요구하지 않는다.
일반 실행도 실제 읽어 결과에 쓴 자료를 따라간다. 쓰기 인자·분기의 근거는 같은 프로그램과 같은 턴의 결과 `$ref`까지 대조한다.
접수한 작업의 정상 진행·완료는 허용한다. 실패·취소·역행·소실은 재확인하며 상태 자체를 조회했다면 판본이 바뀌어도 재확인한다.
이후 쓰기의 필수 전제는 첫 조회와 함께 `execute_ibl`의 `attention`에 넣는다. 이름만으로 조회하지 않는다.

- `return [self:manage_events]{op:"list",year:2030,month:6}`과 `attention=["self:manage_events"]`를 함께 보낸다. 빈 달에 생긴 일정도 반영한다.
  저장 추이도 필요하면 `return [sense:world]{op:"trend",days:2}`에 `attention=["self:manage_events","sense:world"]`를 준다.
  파일·데스크톱 위치 저장본·장치 단건 이력·위임과 미디어 상태·사이트 목록도 지원한다. 감지용 측정·수집은 반복하지 않는다.
- `attention=[{"action":"self:manage_events","match":{"id":"실제ID"},"fields":["time"],"before":["self:write"]}]`로 한 행·열·영향받는 쓰기를 좁힌다.
  `before` 생략 시 모든 쓰기에 적용한다. 시작 액션을 감지할 때는 후속 쓰기만 지정한다.
- 대기 중 도착 후보를 다시 고르려면 위 규칙에 `"rows":"options","where":"return $row.arrival <= $current.time"`을 붙인다.
  새 읽기 전용 호출에서 일정 조회 뒤 `return $options`로 원안 입력 1~128행 중 조건에 맞는 행만 돌려준다. [예시](../../docs/EXECUTION_SIGNAL_CONTROL_DESIGN_2026_12_19.md#133-호출-예시)
- 최대 8개 액션. 생략·검사만 하면 유지, 목록 교체 시 빠진 구독 해제, 같은 액션의 대상 교체는 빼고 재조회한다.
  `attention=[]` 또는 턴 종료 시 해제한다. 수동 보류·승인·접수증 대기는 별개다.
- `attention.actions`, `active`, `skipped`를 본다. `ATTENTION_UNAVAILABLE`(필수 조회 미연결), `ATTENTION_CHANGED`(변경·대조 불가)면
  해당 쓰기는 미시작이다. 앞선 효과를 확인하고 `reuse` 없이 다시 읽어 남은 행동만 판단한다.

### 실행 중 원자료 변경에 따라 보류하거나 목록 다시 고르기

조종실 물음함의 **실행 중인 작업**에서 아직 합류하지 않은 함수·병렬 가지·반복 행 하나를 연다.
그 부분이 읽은 파일, 일정 시각, 날짜별 세계 관측이 있으면 확인할 자료를 고를 수 있다.
이 선택은 주인 화면에서만 받는다. 일반 `steer`로 조건을 만들거나 문서 본문으로 구독 범위를 늘릴 수 없다.

- **변경 시 보류**를 누르면 선택한 판본과 비교한다. 같은 내용의 재저장이나 다른 일정 수정은 넘긴다.
  실제 변경·삭제·판본 확인 실패가 생기면 해당 결과만 보류한다. 새 근거로 보완하거나 수정한 값을 검토해 선택한다.
  바뀌기 전 값과 같은 후보에는 새 조회 근거가 필요하다. 외부 조회를 자동으로 반복하지 않는다.
- 일정이나 세계 관측을 읽은 부분이 **레코드 목록**을 이미 반환한 경우, 선별 조건을 입력하고 **기준으로 선별 후 합류**를 누를 수 있다.
  `$row`는 원래 목록의 한 행, `$current`는 지정한 일정의 날짜·시간·반복 설정 또는 지정 날짜의 관측이다.
  예를 들어 같은 날의 24시간제 HH:MM 도착 시각과 일정 시각을 비교하려면 `return $row.arrival <= $current.time`을 쓴다.
  여유 시간까지 포함한 값이면 해당 칸을 대신 쓴다. 입력 직후와 기준이 바뀔 때 다시 고른다. **새로고침**으로 원래 행 번호를 볼 수 있다.
  합류할 때 선택된 행만 원래 순서로 전달한다. 남은 행이 없으면 빈 목록이다. 뒤 단계는 원래 프로그램대로 실행된다.
- 자동 선별은 호출·정의·람다가 없는 순수 IBL 조건으로 제한한다. 참·거짓 이외의 결과, 자료 삭제, 계산 한도 초과는 보류로 이어진다.
  개별 완료 조건이 있거나 오류 행이 포함된 목록은 지원하지 않는다. 파일은 변경 시 보류만 지원한다.

이 기능은 주인 실행의 열린 부분 하나에 자료 하나를 연결한다. 새로 읽어 안정된 지문을 얻은 로컬 파일은 8 MiB까지 지원한다.
외부 편집 통지가 없는 환경에서도 합류 직전에 대조한다. 합류가 끝난 뒤의 변경은 이미 전달된 값을 되돌리지 않는다.
[구현과 한계](../../docs/EXECUTION_SIGNAL_CONTROL_DESIGN_2026_12_19.md#11-로컬-신호-처리-구현과-검증)를 참조한다.

### 보류한 칸 하나를 다른 결과로 보완하기

병렬 작업이 물러나고 반환 보류로 멈추면 부분 상세가 `part_context`를 준다. 같은 값의 다른 행도 이 표식이 다르다.
해당 판본의 표식과 필요한 입력·기준일만 별도 작업에 전달한다. 부모가 별도 실행을 자동으로 시작하거나 권한을 내주지 않는다.

| 가져올 자료 | 연결 방법 |
|---|---|
| 별도 IBL 읽기 | 같은 프로젝트·접근 주체의 새 요청에 `inputs:{part_context:"…"}`를 넣는다. 읽기 한 건의 원문을 직접 반환한다. 재사용·쓰기·모델·미완료 자료는 받지 않는다. |
| 물음함 답변 | `[self:ask_user]`의 `context`에 표식 문자열 또는 `[{part_context:"…"}]`를 넣는다. 답변자·시각이 붙는다. |
| 위임 | 같은 세션과 프로젝트의 `scope:task` 위임에 표식을 전달한다. 진행 중이면 그 위임에 `steer`로 보완을 요청한다. 확정된 JSON 응답은 `{"part_context":"…","value":25}` 모양이다. |

`[self:task]`의 `wait`로 별도 접수증의 성공을 확인한 뒤 **부모**의 `steer`에 다음 메시지를 보낸다.
예시는 결과 레코드의 amount를 보류한 행의 revenue에 넣는다. `source_ref`에는 실제 task_ref를 준다.

```json
{"protocol":"ibl-part/1","op":"propose","part_id":"…","revision":"…","source_ref":{"kind":"ibl_run","owner":"…","task_id":"…"},"source_path":["amount"],"field":["revenue"]}
```

두 경로는 칸 이름이나 0부터 세는 배열 위치의 목록이다. 생략한 쪽은 전체 값이다. 위임은 value 안에서 선택한다.
화면에서는 ‘추가 조회·답변·위임 결과 연결’을 펼친다. 후보·출처·변경 칸을 보고 `resolve`로 따로 결정한다.
응답이나 직접 입력은 원문 읽기의 증거가 되지 않는다. 변경하지 않은 칸은 원래 근거를 유지한다.
표식은 작업과 판본을 연결한다. 자료의 기준일·대상은 원래 입력과 완료 계약에서 확인하는 범위만 보증한다.

### 합류가 끝난 뒤

`view:{impact:true}`의 `progress.joined`에서 묶음을 찾아 행 목록을 본다. `view:{part_id:"…",impact:true}`로
`progress.part.impact`의 실제 후속 계산·최종 결과 사용 여부·효과 대상과 영수증을 확인한다.
`field:["revenue"]`를 더하면 개별 근거가 있는 반환 레코드의 한 칸을 추적한다. 화면에서는 물음함의
‘접수증으로 지난 작업 보기’에 실행 접수증을 넣는다. 근거가 부족하면 `unknown`이다. 실행되지 않은 가지의 영향은 단정하지 않는다.
`EFFECT_UNCERTAIN`은 독립적으로 확인하기 전까지 재전송하지 않는다. 정정·취소에는 별도의 작업과 권한이 필요하다.

모든 부분 결정이 합류한 뒤, 호출과 정의를 포함하는 앞부분의 원문과 좌표를 그대로 두고 순수 후속 계산을 고칠 수 있다.
수정한 요청에 `check:true,repair:{run_id:"…"}`를 넣어 `repair.inherited_parts`와 영수증 목록을 확인한다.
같은 요청에서 check를 빼고 `repair:{run_id:"…",plan_hash:"…"}`를 준다. 잠금 아래 입력·권한·계약·효과 의존성과
부분 이력 지문을 다시 대조하고 새 외부 호출을 막는다. 미결정이면 원래 요청의 `resume`으로 먼저 합류한다.

### 반복 항목·공유 함수의 실행 scope

`addressing:"scope"`인 boundary는 현재 열린 실행 프레임에서만 제공한다. `scope`는
기존 실행 경로·본문 위치·해당 진입 순번에 묶인 불투명 주소다. 직접 계산하거나 다른
프로그램/실행의 값을 재사용하지 않고 해당 `status.progress.boundaries`의 값을 그대로 보낸다.
`scope_context`는 `route`, `body_id`, `entry_ordinal`을 보여 준다. route의 반복 인덱스는
0부터 시작하며, 함수 호출과 중첩 반복의 경로도 보존한다. 입력 본문은 이 좌표에 싣지 않는다.

한 반복 항목에서 접수한 변경은 그 항목의 다음 호출에만 적용한다. 같은 본문을 실행하는
다른 항목·함수 호출에는 적용하지 않는다. 아직 시작하지 않아 scope가 없는 항목은 조향하지
않으며, 프레임이 종료되면 미도달 요청은 `not_applied` / `scope_closed`가 된다.
종료된 scope·다른 위치의 scope·scope 누락은 거절한다. 새 작업이나 효과 소유자를 만들지 않는다.

동일 계획을 재개하면 같은 실행 좌표와 적용된 인자를 복원하여 기존 영수증을 재사용한다.
이전 버전의 전역 node 주소로 접수한 요청은 같은 계획의 재개에서도 그 주소를 유지한다.
병렬 분기의 취소 검사 간격은 서로 공유하지 않으며, 한 번 관측한 취소는 그 실행에서 유지한다.

### 쓰기를 포함한 병렬·each의 자원 경계

쓰기 인자의 `resource_policy:"admitted"`는 현재 실행의 모든 병렬 입장 자원 범위를 지킨다는 뜻이다.
같은 계획의 읽기·순수 부품에는 `resource_policy:"admitted"`가 표시될 수 있다.
병렬 진입 때 해석한 분기별 읽기/쓰기 자원 목록을 중첩 실행에도 전달한다. 변경할 호출이
그 범위를 벗어나면 `not_applied / PARALLEL_RESOURCE_CHANGED`로 남기고 원래 인자로 진행한다.
분기의 다른 호출을 위해 이미 확보한 자원으로는 바꿀 수 있다. 형제 분기 자원이나 확보하지 않은
새 자원으로 넓히지는 못한다. 미상 입장 범위를 새 대상의 사용 허가로 간주하지 않는다.
변경 전후 자원 자체를 해소할 수 없으면 `write_resource_changed_or_unknown`이다.

조향 결과가 다음 호출의 자원에 영향을 주는 경우도 효과 전에 검사한다. 후속 호출이
입장 때 확인한 자원 신원·접근 방식 밖으로 나가거나, 알려진 범위가 미상으로 바뀌면
`PARALLEL_RESOURCE_CHANGED`로 중단한다. 중첩 병렬은 바깥과 안쪽의 범위를 모두 지켜야 한다.
기존 입장 검사에서 미상으로 처리한 접근 범위를 새로 좁혔다고 주장하지 않으며,
미상 자원 사이의 병렬 충돌을 허용하도록 입장 검사를 완화하지 않는다.

이 검사는 외부 프로세스의 파일 변경을 잠그는 전역 잠금이나 모든 어댑터의 공통 CAS가 아니다.
파일의 원자적 교체로 inode가 바뀌어도 같은 경로 신원은 유지한다. symlink가 다른 대상으로
바뀌어 확인된 자원에서 벗어나면 조향 이후 호출은 시작하지 않는다. 원래 권한·판본 검사는 유지한다.

마지막 호출 중 취소가 들어와도 실행 완료 직전에 다시 확인한다. 이미 반환된 값은
`partial_wire`에, 외부 효과는 기존 영수증에 보존하며 전체 실행을 성공으로 보고하지 않는다.
취소가 완료된 쓰기를 되돌렸다는 뜻은 아니다.

### 다음 순수 함수 호출의 본문 변경

`controls:["arguments"]` 경계는 위의 `changes` 요청을 받는다. `controls:["definition"]`은
정적으로 이름을 아는 순수 함수의 다음 호출이며, 같은 JSON에서 `changes` 대신
`"definition":"return $n*3"`처럼 IBL 본문을 보낸다. 두 필드는 동시에 보낼 수 없다.
`expected_args_hash`는 파이프 주입과 기본 인자 평가까지 마친 전체 명명 인자의 지문이다.
기대 `revision`은 원래 정의·반환 계약에 묶여 있고, 같은 경계에 먼저 적용된 본문이 있으면
뒤 요청은 `definition_revision_mismatch`다. 접수 단계에서 컴파일하지 못하면 요청 자체를 거절한다.

첫 지원 범위는 별도 annotation/완료 계약이 없는 순수 이름 함수다. 반환의 기본 타입이
Union/Callable/ForeignRef인 함수는 제외한다. 교체 본문(최대 65,536자)은 함수 인자와 순수 값
연산·제어만 쓰며 외부 호출·새 함수·람다·부품 참조를 만들지 못한다. 기본 반환 타입과
뒤쪽 소비자의 기존 타입 검사, 바깥 작업의 완료 기준을 유지한다. 함수 저장소 판본을 고치거나
이미 실행 중인 프레임을 바꾸지 않는다. 같은 코드의 다른 호출·다른 반복 scope는 그대로다.

부모 실행의 단계·행·시간 예산, 취소, 입력 Binding과 필드 근거를 공유한다. 본문 사건에는
교체 정의 지문과 원래 호출 좌표를 남긴다. `applied`는 본문 선택이지 계산 성공이나 목표 달성이
아니다. 실행 실패는 원래 작업의 실패로 전달한다. 동일 실행의 resume와 종료 후 repair는
원래 정의·입력·조건의 의존성 증명이 유지될 때만 적용 본문을 재계산하고 완료된 외부 효과는
기존 영수증으로 재사용한다. 이미 적용한 본문을 새 코드로 소급 교체하지 않는다.

## 실행 중인 프로그램 제어

`run_command`의 `mode:"session"` 또는 등록 Script `프로세스실행`이 프로세스를 시작한다.
후자는 `{command,cwd,io:"pipe"|"pty",request_id,yield_ms,lifetime}`를 받는다.
기본 수명은 현재 task이며, 개발 서버처럼 대화 턴 뒤에도 남길 실행은 `lifetime:"session"`을 명시한다.
로컬 실행은 macOS 작업 폴더 쓰기 샌드박스를 사용한다. 지원하지 않는 몸에서는 능력을 꾸미지 않고 거절한다.
원격 PC는 `[limbs:guestpc]{op:"shell",mode:"session",cmd,limb,cwd,request_id}`이며,
헬퍼의 `process_session:1`이 필요하다. 원격은 PTY이며 pipe를 지원한다고 보고하지 않는다.

```ibl
$r = [self:script]{op:"run",id:"프로세스실행",args:{command:"python3 -u ask.py",cwd:"/작업/폴더",io:"pipe",request_id:"ask-1"}}
$s = [self:task]{op:"status",ref:$r.task_ref,cursor:0,limit_bytes:65536,wait_ms:1000}
[self:task]{op:"control",ref:$r.task_ref,generation:get($s.progress,"generation"),request_id:"answer-1",action:"input",text:"대답",newline:true}
[self:task]{op:"control",ref:$r.task_ref,generation:get($s.progress,"generation"),request_id:"eof-1",action:"eof"}
[self:task]{op:"wait",ref:$r.task_ref,timeout:10}
```

- IBL에서 프로세스 상세는 `status.progress`로 읽는다. `progress.output`은 바이트 offset과 stdout/stderr(PTY는 combined)를 제공한다. 원본은 base64다.
  다음 조회는 `history_cursor`를 전달한다. UTF-8 문자의 중간에서 청크가 갈릴 수 있으므로 무손실 결합은 base64를 쓴다.
- `control`은 `input`, `eof`, `interrupt`, `resize`를 받는다. `resize`는 cols·rows가 필요하다.
  `steer`는 에이전트 지시용이며 프로세스 stdin과 다르다.
- 입력은 generation과 request_id로 중복을 막는다. 동일 ID의 내용 변경은 거절한다.
  `delivered`는 OS에 전달됐다는 뜻이며 프로그램이 읽거나 처리했다는 증거는 아니다.
  `partial`은 bytes_written만 전달됐다는 뜻이다. `delivery_unknown`은 자동 재전송하지 않는다.
- 출력 보존 한도는 1MiB다. `gap`이면 이전 바이트가 유실된 구간이다.
- `cancel`은 실행 트리를 종료한다. `interrupt`는 프로그램에 Ctrl+C를 전달한다.
- 로컬 실행 소유자와 원격 헬퍼가 프로세스를 소유한다. 허브 재기동은 명령 재실행이 아니다.
  소유자가 죽으면 interrupted/유실로 취급하며 저장된 PID에 새로 붙지 않는다.
- GUI와 AI의 입력 소유권은 30초 임대로 충돌을 거절한다.

## 대화 시점 복구

등록 Script `대화복구`는 현재 대화의 `list`, `preview`, `apply`, `status`를 제공한다.
`preview`에는 checkpoint·mode(files/conversation/both), `apply`에는 미리보기의 id를 preview로 전달한다.
적용은 kind:rewind 접수증을 반환하고 독립 실행자가 기존 턴과 그 작업을 중단한 뒤 진행한다.
파일 적용을 시작한 뒤에는 중단 대신 같은 복구 ID로 재시도한다.

대화 화면의 **되돌리기**에서 요청 직전 시점·파일만·대화만·둘 다를 선택할 수 있다.
현재 상태를 별도 복구점으로 보존하고 원문은 삭제하지 않는다. 충돌과 만료된 미리보기는 재조회한다.
복구 범위는 `tracked_changes`다. 공통 적용기를 거친 파일 쓰기·텍스트 편집·파일 복사/이동/삭제·패치·LSP 편집을 추적한다.
임의 셸 쓰기, DB 트랜잭션, 네트워크 요청을 복구했다고 주장하지 않는다.
