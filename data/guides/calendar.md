# 캘린더 일정과 예약 실행

약속·기념일을 기록하거나 지정 시각에 알림과 작업을 실행할 때 쓴다. 채널·파일·웹훅 조건으로 시작하는 자동화와 이미 등록된 트리거의 관리는 [trigger.md](trigger.md)를 연다.

## 일정을 찾거나 고칠 때

```ibl
[self:manage_events]{op:"list", year:2026, month:5}
```

목록의 `items`에서 제목·날짜·대상을 확인하고 해당 `id`를 수정·삭제의 `event_id`로 쓴다. 생성·수정 직후에는 응답의 `event`로 실제 저장한 날짜·시간·반복을 확인한다. 이후 상태가 필요할 때 목록을 다시 읽는다.

## 캘린더에 기록할 때

```ibl
[self:manage_events]{op:"create", title:"결혼기념일", date:"2020-05-15", type:"anniversary", repeat:"yearly"}
```

약속은 `appointment`, 생일은 `birthday`, 기념일은 `anniversary`다. 날짜는 `YYYY-MM-DD`, 시각은 24시간제 `HH:MM`으로 쓴다. 생일·기념일은 시작 날짜에 `yearly`, 한 번 있는 약속에는 `none`을 지정한다. 실행할 행동이 없는 일정은 캘린더에만 남는다.

## 알림이나 작업을 예약할 때

```ibl
[self:manage_events]{op:"create", title:"주간 회의 알림", type:"schedule", repeat:"weekly", weekdays:[0], time:"09:00", event_action:"send_notification", action_params:{title:"주간 회의", message:"회의 시간입니다."}}
```

- `weekly`의 `weekdays`는 월요일 0부터 일요일 6까지다. 일간은 `daily`, 월간은 `monthly`, 시간 간격은 `interval`과 `interval_hours`를 쓴다. 1회 실행에는 요청에서 정한 미래 날짜와 시각을 넣는다.
- 확정된 IBL 작업은 `do`에 문장을 담는다. 이미 있는 스위치를 예약하면 `[self:switch]{op:"list"}`에서 ID를 확인한 뒤 `event_action:"run_switch"`와 `action_params.switch_id`를 쓴다. 저장된 워크플로를 실행할 때는 `run_workflow`에 `workflow_id`와 필요한 `params`를 함께 준다.
- 사용자가 “몇 분 뒤”라고 했으면 `[self:schedule]`의 `minutes` 또는 `seconds`와 `pipeline`으로 상대 시간을 지정할 수 있다. 등록 응답을 확인한 뒤 예약 시각까지 실행을 맡긴다. `run_now`는 이미 등록된 실행 이벤트를 사용자가 **지금** 실행해 달라고 할 때 쓴다.
- 사용자가 요청한 일정만 등록한다. 예약 완료 보고에는 저장된 시각과 반복을 적는다.

2026-09-09 실측에서 정기 보고서 발행을 소유한 트리거를 끄자 캘린더의 미러 이벤트도 비활성화됐다. 기존 자동화는 어느 원장에 등록됐는지 확인하고 소유한 쪽에서 한 번 수정한다. 일정 등록·검증의 구현은 `backend/cognition/system_ai_tools.py`의 `_execute_manage_events`와 `calendar_rules.py`에 있다.
