# 재기동 제어 단일화와 조건부 blue/green 설계

> **2026-12-03 부분 대체**: 이 문서의 RED 예약 적용·수행자(`red_apply`·`red_watchdog`·`restart_helper`) 행은 [한 길 설계](SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)로 없어졌다. 제어자 단일화(R0·R1)는 그대로다.

상태: **R0·R1 구현·검증 완료, 결과와 한계는 §9**. 설계 기준: 정본 main `777430f9`, 2026-09-11.
관련: [단순화 수리 기록](SYSTEM_SIMPLIFICATION_PLAN.md), [실행 원장 조회 설계](EXECUTION_TRACE_VIEW_DESIGN_2026_09_11.md).

## 1. 결정

**재기동 제어의 단일화는 필요하다. 완전한 blue/green은 현재 필수라고 판단할 근거가 부족하다.**

우선 구현할 것은 한 제어자가 새 작업 접수 차단, 기존 작업 종료 대기, 코드 사전검사, 재기동, 복구를 책임지는 구조다. 이것만으로도 서로 다른 타이머와 복구 주체의 충돌을 줄일 수 있다. 다음으로 부작용 없는 후보 준비를 만든다. 두 세대가 동시에 사용자 작업을 실행하는 blue/green은 이 두 단계 이후에도 측정된 중단 비용이 크면 도입한다.

`/health`가 초록이면 새 포트로 바꾸는 정도로는 충분하지 않다. 아래 사실 때문에 Fable의 “안전 9겹을 2겹으로 대체”라는 수량 목표는 채택하지 않는다. 기존 장치가 보장하던 기능은 새 소유자가 검증을 마친 것만 은퇴시킨다.

## 2. 구현 전 코드에서 확인한 사실

| 근거 | 현재 동작 | 설계상 의미 |
|---|---|---|
| [api.py](../backend/api.py) `lifespan` | 부팅 시 일정·채널·창고 폴러, 터널, 기기 등록, 공급/수집 작업 등을 시작 | 두 번째 정상 부팅은 수동 대기 프로세스가 아니다. 중복 실행·쓰기 가능 |
| 같은 파일 `/health` | healthy와 live episode ID를 반환. 관측 예외 때 빈 목록으로 남을 수 있음 | 생존, 관측 실패, 실행 준비를 분리해야 함 |
| [quiescent_reload.py](../backend/base/quiescent_reload.py) | 진행 턴을 기다리지만 상한/관측 불능 뒤 재기동 경로 존재 | 대기 종료와 안전한 인계는 다른 판정 |
| [reload_gate.py](../backend/base/reload_gate.py) | 파일 표식, 단계별 TTL, 부팅 회수 | 제어자의 수명 상태로 이관하되 새 일 거절 의미 보존 |
| [red_apply.py](../backend/datastore/red_apply.py), [red_watchdog.py](../backend/datastore/red_watchdog.py) | 편집자 밖 프로세스가 적용·검증·복구 수행 | 자기 죽음 이후 조치는 외부 소유자가 계속 맡아야 함 |
| [backend_keeper.sh](../scripts/backend_keeper.sh) | 고정 포트 health, 3회 확인, 부팅 유예, 프로세스 정리·재시작 | 후보와 현역을 구분하지 않는 기존 소생 명령을 다중 세대에 그대로 사용하면 안 됨 |
| [backend-process.js](../frontend/electron/backend-process.js), [start.sh](../start.sh) | 기동·종료·keeper와 고정 포트의 또 다른 제어 입구 | 하나의 요청 계약으로 합류시켜야 함 |
| [chat_runs.py](../backend/services/chat_runs.py), [execution_workers.py](../backend/base/execution_workers.py) | 연결 종료 뒤에도 승인된 작업/워커가 계속될 수 있음 | WS 개수나 채팅 active 맵만으로 drain 완료 판정 불가 |
| [api.py](../backend/api.py) 종료부 | 터널 소유자 정리, 큐 drain, 종료 시한 | 단순히 옛 프로세스를 두면 자연 종료한다는 가정 불가 |

이 표는 코드 조사다. 최신 운영 중단 횟수·중단 시간·메모리 여유는 이번에 측정하지 않았다. 과거 사고 주석을 현재 빈도로 환산하지 않는다.

## 3. 첫 구현 범위: 단일 현역 재기동

### 3.1 소유자와 요청

백엔드 워커 밖에 `restart_controller`를 둔다(제안 이름). 기존 keeper를 단계적으로 이 제어자의 감시/복구 루프로 바꾸고, 별도 경쟁 데몬을 추가하지 않는다. 개발 리로더·RED 적용·Electron·시작 스크립트는 제어자에게 요청한다.

요청은 `request_id`, `reason`, `expected_generation`, `artifact_digest`, `policy`를 가진다. 같은 request_id 재전달은 새 재기동을 만들지 않는다. 다른 요청은 직렬화하며, 적용 대상 코드가 달라지면 새 검사가 필요하다. 편집 중인 파일 묶음의 일관된 manifest/hash를 검증 직전과 적용 직전에 대조한다.

제어 상태는 다음 항목만 영속화한다. 경로·이름은 구현 때 data_ownership에 선언한다.

- 상태 버전, 작업 ID, 현재/후보 generation, 코드 digest, 요청 이유
- 프로세스 PID와 시작 신원/기동 nonce, 현재 단계, 마지막 결과, 단계별 마감 시각
- 취소/복구 정책과 마지막으로 관측한 실제 작업 소유자

원자적 파일 교체와 내구성 처리를 사용하고, 운영체제 수준 단일 소유 잠금을 둔다. PID 파일의 존재나 PID 숫자만으로 소유권을 판단하지 않는다. 제어자 재시작은 상태 기록과 실제 자식 프로세스를 대조한 뒤 이어 간다. 제어용 상태는 실행 원장 물리 통합에 의존하지 않는다.

### 3.2 상태 전이

```mermaid
stateDiagram-v2
    [*] --> ACTIVE
    ACTIVE --> CHECKING: 교체 요청
    CHECKING --> ACTIVE: 검사 실패 / 요청 철회
    CHECKING --> DRAINING: 검사 통과와 접수 차단
    DRAINING --> ACTIVE: 교체 보류 / 접수 복구
    DRAINING --> STOPPING: 실제 작업 0 확인
    STOPPING --> STARTING: 옛 실행 프로세스 종료 확인
    STARTING --> ACTIVE: 새 세대 준비와 활성화 완료
    STARTING --> RECOVERING: 부팅 실패
    RECOVERING --> ACTIVE: 호환 가능한 이전 세대로 복구
    RECOVERING --> FAILED: 안전한 복구 불가
```

- 새 최상위 작업의 접수 차단과 active 작업 등록을 같은 동기화 경계로 만든다. “0 확인 직후 새 작업 시작” 경쟁을 차단한다.
- 기존 작업의 자식 호출·도구 종료·대화 저장·결과 회수는 drain 중에도 허용한다. 전역 HTTP 503으로 기존 작업의 MCP 재진입까지 막으면 교착한다. 검증된 parent execution 신원으로 기존 작업의 연속임을 판단한다.
- 관측 가능한 대상: GUI/HTTP/MCP 최상위 실행, 스케줄·채널에서 접수한 작업, 위임 자식, 도구의 별도 스레드/프로세스, 종료 후 저장 작업. 에피소드·UI 연결·스레드 수는 보조 신호이며 단독 정답이 아니다.
- 완료 카운터는 실제 작업의 finally에서 해제한다. HTTP/WS 타임아웃과 소켓 종료만으로 해제하지 않는다. 취소 요청과 실제 중단 완료도 분리한다.
- 살아 있지만 작업 상태를 알 수 없으면 `UNKNOWN`이다. 자동 교체는 보류한다. 죽음/부팅 지연/관측 실패를 하나의 0건으로 합치지 않는다.
- 예정된 교체의 대기 상한이 지나면 기본은 보류·접수 복구다. 강제 중단은 요청에 명시된 별도 정책만 허용하고 잘린 실행을 interrupted로 기록한다. 이미 발생한 외부 효과를 취소 성공으로 표현하지 않는다.
- 현역 크래시는 별도 복구 사건이다. 실제 프로세스 트리의 종료를 확인하고 새 현역을 시작한다. 응답 유실만으로 이전 외부 작업을 자동 재실행하지 않는다.

### 3.3 준비 상태

기존 `/health`와 `/ping`의 호환 응답은 유지하고, 제어자 전용 상태 계약을 추가한다(제안: 내부 `/runtime/status`). 예시 필드:

`generation, code_digest, phase, readiness, active_roots, active_children, pending_finalizers, ownership, observed_at, errors`

`readiness`는 `starting/ready/degraded/failed/unknown`을 구별한다. 필수 구성요소는 해당 설치의 활성 기능에 따라 선언하고, 선택 기능 실패와 서비스 인계 불가를 구분한다. 필드 누락을 준비 완료로 읽지 않는다. 모니터는 세대와 code_digest까지 대조한다. 제어 API는 로컬 소유 인증을 적용하며 외부 프록시 경유를 무조건 localhost로 신뢰하지 않는다.

## 4. 두 번째 단계: 부작용 없는 후보 준비

부팅을 `inspect → prepare → activate → deactivate`로 나눈다. 현재 lifespan의 서비스 시작뿐 아니라 import 부작용, boot_common, DB 생성/마이그레이션, 기기 등록, 자동 다운로드도 조사한다.

후보는 기본적으로 다음 권한이 없다: 운영 DB/설정 쓰기, 스케줄·폴러·터널 소유, 모델/외부 API 호출, 사용자 작업 접수, 공개물 발행. 허용된 읽기와 일시 작업 공간만 쓴다. 플래그를 믿는 수준을 넘어 시험에서 DB·파일·네트워크·자식 프로세스 부작용을 적발한다. 필수 라이브 경로가 이를 보장하지 못하면 해당 준비 검사를 격리된 데이터 사본에서 한다.

코드 root와 사용자 data root를 분리해야 한다. 현재 `__file__` 기반 경로와 동적 패키지/설정 로딩을 감사한다. 후보를 같은 가변 checkout에서 띄우고 옛 워커가 변경 후 파일을 lazy import하게 두면 세대 격리가 성립하지 않는다. 배포용 불변 코드 산출물과 digest를 사용한다. 이는 개발용 새 clone/브랜치가 아니며, 정본 main의 빌드 산출물이다. 사용자 비밀과 DB를 산출물에 복사하지 않는다.

후보 검사가 끝나도 최초 도입은 **옛 현역 drain/종료 → 후보 활성화**로 진행한다. 작은 접수 중단은 허용한다. 후보 단계의 캐시가 활성화 때 읽은 설정·권한·DB 버전과 일치하는지 다시 검증한다.

## 5. 완전한 blue/green을 다시 결정할 조건

앞 단계의 대표 실행에서 다음을 측정한다: 재기동 요청~적용 시간, 접수 불가 시간, 완료 전 잘린 실행, 중복 외부 효과, 부팅 실패 복구 시간, 후보 준비의 최고 RSS. 필수 효과는 중복 0·허위 완료 0·안전한 실패 복구다. 중단 시간 목표와 메모리 한도는 이 기준선과 사용 환경에서 정한다. 임의 수치를 현재 시스템의 SLA로 선언하지 않는다.

그 후에도 해결해야 할 장기 실행의 중단 비용이 분명할 때만 다음 구조를 설계/구현한다.

1. 공개 주소/포트는 안정된 앞단이 소유한다. 백엔드 세대는 내부 포트에만 bind한다. 그 앞단도 장애 소유자·재시작 계약이 필요하다.
2. 기존 WS와 스트림은 연결된 세대로 고정한다. 진행 작업의 cancel/steer/MCP 재진입도 generation+execution 신원으로 원래 세대에 전달한다. 새 연결의 새 작업만 새 세대로 간다. 스위치만으로 소켓을 이식할 수 있다고 가정하지 않는다.
3. 스케줄·폴러·터널의 소유권은 하나만 활성이다. generation을 실은 소유 토큰과 실행 직전 검증을 도입한다. TTL 만료만으로 새 소유자를 켜면 멈췄던 이전 프로세스가 재개할 수 있다. 이전 소유자의 정지 확인 또는 효과 경계의 실질적인 차단이 필요하다.
4. 이미 승인된 옛 작업과 새 작업의 동시 DB/파일 쓰기를 허용하려면 저장소별 동시성·캐시 정합·외부 효과 중복 방지를 검증한다. singleton lease 하나는 모든 사용자 작업을 막아 주지 않는다. 준비가 안 된 저장소는 기존 세대가 끝나기 전 새 쓰기를 허용하지 않는다.
5. 외부 시스템이 idempotency를 지원하면 논리 operation ID를 사용한다. 지원하지 않으면 전송 후 응답 유실을 `effect_unknown`으로 남기며 무조건 재전송하지 않는다. “정확히 한 번”을 전체 외부 세계에 보장하지 않는다.
6. 두 버전이 함께 쓰는 기간의 스키마 호환성을 확인한다. 파괴적 마이그레이션은 동시 세대 방식에서 제외한다. 코드 롤백이 이미 쓴 DB/외부 효과까지 되돌리는 것은 아니다.
7. 원격 인증 세션과 MCP/브라우저의 메모리 상태를 소유·공유·재인증 중 어떻게 처리할지 정한다. 신뢰된 proxy 정보만 전달하고 임의 forwarded 헤더의 인증 우회를 시험한다.
8. 메모리 한도를 넘으면 후보를 폐기하고 기존 단일 현역 방식으로 돌아간다. 개발/패키지/macOS/Windows, 폰의 시작·종료 계약을 각각 검증한다.

## 6. 구현 묶음과 완료 기준

| 순서 | 변경 | 통과 기준 |
|---|---|---|
| R0 | 모든 기동/종료/재기동 입구와 실제 작업 경계 지도, 관측 상태 구분 | 미관측을 0으로 처리하지 않고 현재 부하의 기준선 확보 |
| R1 | 외부 제어자, 직렬 요청, 단일 현역 drain/재기동, RED/keeper 이관 | 접수 경쟁·제어자 사망·기동 실패·의도적 종료 시험 통과 |
| R2 | 부팅 단계 분리, 불변 코드 산출물, 후보 준비 | 후보 운영 부작용 0, 코드/데이터 경로 격리, 메모리 한도, 실패 시 현역 유지 |
| R3 | 안정 앞단과 두 세대 동시 처리 | §5의 모든 선행조건과 실제 필요성 측정 충족 후 별도 착수 |

기존 안전장치 제거는 R1/R2의 기능별 대응표를 작성한 뒤 한다. keeper의 크래시 감시, preflight, 사용자 의도적 종료, RED 검증/복구는 필요 기능이다. 파일 개수 감소가 완료 조건이 아니다.

필수 장애 주입: 각 상태 저장 직전/직후 제어자 사망, 새 작업 등록과 drain 경쟁, 응답만 느린 현역, 실제 현역 사망, 도구가 타임아웃 뒤 계속 실행, 후보 부작용 시도, 오래된 generation의 명령, PID 재사용, 포트 점유, 후보 설정 손상, 모든 창 닫기, 재시작 뒤 동일 요청 재전달. 외부 송신은 시험 어댑터로 대체한다.

R0/R1은 기존 동작 회귀(`test_quiescent_reload`, `test_preflight_restart`, `test_red_apply_turn_cut`, `test_worker_lifecycle`, `test_chat_run_isolation`, `test_remote_session`)와 전체 backend 검사를 실행한다. Electron 변경 시 TypeScript·빌드·실제 종료/재시작도 확인한다. 각 실패 지점에서 남은 실제 작업, 원장 상태, 제어 상태를 함께 검증한다.

## 7. 다른 세션에 넘길 요청

> 정본 `/Users/kangkukjin/Desktop/AI/indiebizOS`의 AGENTS.md와 이 문서를 읽고 R0→R1을 구현하라. 현재 코드를 재확인하고 단일 현역 재기동의 소유권부터 모아라. R2는 R1 검증 뒤 진행하고, R3의 동시 실행 blue/green은 측정과 선행조건 없이 구현하지 마라. 기존 승인된 작업·취소·재개·의도적 종료 의미를 보존하고, 실제 외부 송신 없는 장애 주입으로 검증하라. 새 브랜치/clone 없이 정본 main에 검토 가능한 묶음별로 커밋하고 이 문서에 결과를 기록하라.


## 8. R0 조사 결과 (2026-09-11)

정본 main에서 조사했다. 17:19 KST 단회 실측: `/health` 200, 0.010초,
`live_turns=[]`. 리로더 PID 571/RSS 103.3 MiB, 실행 워커 PID 584/RSS 633.3 MiB,
keeper PID 65566/RSS 2.0 MiB. 이는 **에피소드 0의 관측**이며 실제 실행·저장 작업
0의 증거가 아니다. 기존 계약에는 그 전수를 답하는 경계가 없었다. 과거 중단 비용은
이 표본에서 추정하지 않는다. R1 시험에서 제어 시간·접수 중단·복구 시간을 별도 측정한다.

### 입구와 수명 지도

| 입구 | 현재 소유/경쟁 | R1 귀속 |
|---|---|---|
| `backend/api.py` 직접 실행, Electron 개발/패키지 Python spawn | uvicorn 마스터/워커, 개발 WatchFiles | import 부작용 전에 외부 제어자로 합류; 워커는 reload 없이 1개 |
| `start.sh` | 시작 때 포트/이름 kill, 별도 keeper spawn, EXIT trap 소탕 | 같은 제어자 시작·의도적 종료 요청 |
| `scripts/backend_keeper.sh` | health 3회+유예 후 포트/이름 kill | 같은 제어자의 호환 실행 입구; 별도 감시 루프 폐지 |
| `quiescent_reload` | live episode 관측→TTL 관문, cap/unknown 강행 | 파일 변경 요청만 발급; 검사·drain·교체는 제어자 |
| `red_apply` | 예약 턴/증류 기다림, 독자 관문, 적용 | 예약 턴 저장 계약 유지, 실제 drain·적용 직렬화는 제어자 |
| `red_watchdog`, repair prepare/finalize | 백업 검증/복원, keeper pause 표식 | 백업/검증 기능 유지, 제어자가 사망 뒤 복구 소유 |
| Electron 모든 창 닫기 / start.sh INT·TERM·EXIT | 의도 표식 후 그룹·포트·이름 kill | 의도 표식/요청을 먼저 영속화, 소유 신원을 검증한 프로세스 트리만 종료 |
| `scripts/preflight_restart.py` | episode DB+미예약 repair staging, UNKNOWN=2 | 사전검사 기능 유지; 실행 소유 관측을 대체하지 않음 |
| `scripts/restart_electron.sh`, 앱 런처 | Electron 재시작 | Electron 동일 시작/종료 경유 |
| 폰 `phone_api` | 별도 몸의 부팅/종료 | R1 데스크탑 제어자 밖; 기존 계약 보존 |

실행 경계: `ChatRuns.begin/invoke`(WS 분리 후에도 수명 유지),
`api_ibl.execute_ibl_code`(HTTP 대기 종료 뒤 실제 to_thread 계속), `cognitive_stream`
(프로젝트·시스템 AI·위임·채널 공통), `calendar_manager._execute_task`,
채널 수신/발송·내부 위임 큐, `execution_workers`(submit에서 문맥 인수, 실제 finally),
도구의 스레드/프로세스와 `cognitive_distill`/`distill_queue` 저장이다.
취소 플래그, WS active map, episode ended_at 어느 하나도 완료 카운터로 쓰지 않는다.
MCP의 agent/task/episode ID는 추적용이며 drain 통과 자격으로 신뢰하지 않는다.

R0 관측 구분: `/health`의 기존 list 필드는 호환 유지하고
`live_turns_observation=known|unknown`을 추가했다. 관측 예외가 난 빈 목록은 리로드/RED
프로브가 UNKNOWN으로 읽는다. R1의 `/runtime/status`만 실제 교체 준비를 판정한다.

## 9. R1 구현 결과 (2026-09-11, R2·R3 미착수)

정본 main에서 구현했다. `restart_controller`가 한 현역의 접수 차단·종료 대기·재기동·복구를
소유한다. 두 현역 또는 준비 후보를 동시에 실행하지 않는다.
구현 커밋: R0 `6c07cdbc`, R1 `b32e563a`(둘 다 정본 main). 최종 정본 제어 상태는
ACTIVE/ready/known이고 실행 digest가 현재 코드 manifest와 일치함을 확인했다.

### 구현과 기존 기능의 대응

| 기존 기능 | R1 소유자·보존한 계약 |
|---|---|
| uvicorn WatchFiles / quiescent reload | `restart_controller`가 개발 코드 manifest 변경을 요청으로 기록. 워커는 `reload=False`. `quiescent_reload`는 진단/요청 호환 입구이며 중단 권한 없음 |
| keeper 크래시 감시·부팅 유예 | `restart_process`의 PID+출생 신원으로 실제 사망 확인. 느린 HTTP는 UNKNOWN. STARTING 300초, 일반 drain 기본 600초 후 보류·접수 복구. keeper 셸은 같은 제어자의 실행 입구 |
| 파일 관문 TTL | `runtime_work.WorkRegistry`의 동일 RLock 안에서 접수와 차단. 등록은 제출 전에, 해제는 실제 finally 뒤. 관리 워커는 TTL로 차단을 풀지 않음 |
| GUI·HTTP·MCP 실행과 위임 | `chat_runs`, HTTP ASGI 수명, IBL/인지 실행, 위임 큐에서 예약. WS 분리·HTTP 타임아웃·취소 요청만으로 완료 처리하지 않음 |
| 기존 작업의 MCP 재진입 | 살아 있는 실행 그룹에 연결된 임의 capability를 내부 헤더/stdio 환경으로 전달. 모델이 주는 task/episode ID는 접수 자격이 아님. 결과 조회·취소·steer는 drain 중 허용 |
| 기존 원격 작업의 완료 통지 | `/limb/resident/events`도 동기화·결과 회수와 함께 drain 중 허용한다. 등록/설치 신원과 작업 소유권 검사는 유지하고 새 작업은 접수하지 않는다. 사건 ACK가 유실돼 재전송돼도 결과는 한 번만 반영하며, 완료 통지를 기다리는 턴이 재기동 대기를 해소할 수 있어야 한다. `test_api_runtime`의 실제 원장·인증·중복 ACK 검사와 `test_limb_client`의 수신 대기 중 독립 결과 전송 검사로 검증한다. |
| 도구·최종 저장 | 실제 Thread/ThreadPool/async task/subprocess 종료와 증류 큐 finally 추적. 별도 서비스 루프는 제외하고 폴러가 작업을 접수하는 경계에서 등록. 도구 프로세스 영수증으로 워커 사망 뒤 발견했던 자손도 회수 |
| RED 예약 적용·검증·복구 | `red_apply`가 예약 턴 종료를 기다린 뒤 요청. 제어자가 drain/종료 뒤 `restart_helper`에 실제 적용/검증을 맡김. 수행자 receipt 뒤 사망은 재적용하지 않고 검증된 백업만 복원. 이전 코드 digest 재대조 후 재부팅·검증 |
| Electron·start.sh·전체 창 닫기 | 같은 `api.py start/shutdown --wait` 계약. 의도적 종료를 먼저 내구 기록하고 소유 프로세스만 종료. 종료와 즉시 재실행이 겹치면 이전 제어자 잠금 해제까지 대기 |
| 기존 설치의 실행 중 리로더 | `runtime_legacy`가 마스터·실행 워커·직계 keeper의 출생 신원 영수증을 기록. 최초 제어자 시작이 이를 채택하고 기존 keeper만 종료한 뒤 같은 drain 절차로 이관 |

`data/restart_control/`는 `data_ownership`에 선언한 로컬 제어 상태다. 상태/요청/결과/
워커·도구·RED 수행자 영수증을 원자 교체+fsync로 기록하고 커널 파일 잠금으로 제어자와
워커를 각각 단일화한다. private 디렉터리와 파일 권한을 사용하며 git에서 제외한다.
제어자 재기동은 기존 generation/receipt/permit을 재채택한다. 동일 request_id를 재전달해도
완료된 요청의 결과를 재사용하며 다른 코드·정책으로 같은 ID를 바꾸면 거절한다.

`/runtime/status`는 세대·digest·실행 소유와 필수 boot/IBL/lifespan 준비를 별도로 보고한다.
선택 부팅 실패는 degraded다. 로컬 소켓+비밀 인증을 요구하고 임의 forwarded 헤더를
거절한다. 원장에 활성 에피소드가 있는데 등록된 실행 소유자가 없으면 UNKNOWN이다.
관측 실패로 살아 있는 프로세스를 죽이지 않는다. 강제 정책은 명시 요청에만 있으며
실제 종료 뒤 CUT/중단 소유자와 `effect_unknown`을 기록한다. 크래시 복구는 사용자
작업을 재전송하지 않는다. `FAILED`에서는 자동 재기동을 반복하지 않고 명시 재시도를 받는다.

운영 명령(저장소 루트의 고정 .venv):

```bash
.venv/bin/python3 backend/api.py start
.venv/bin/python3 backend/api.py restart --wait
.venv/bin/python3 backend/api.py status
.venv/bin/python3 backend/api.py shutdown --wait
```

`start`는 제어자 수명 동안 실행된다. 앱과 start.sh가 프로세스 관리를 맡는다.
재기동 취소는 `restart_protocol.request(..., operation="cancel", payload={"request_id": ...})`로
drain 단계까지만 가능하다. 개발 파일 요청이 보류되면 같은 digest를 무한 재시도하지
않는다. 작업 종료 후 명시적 restart 또는 새 코드 변경이 새 요청을 만든다.

### 검증과 남은 조건

장애 주입은 임시 코드/데이터, loopback HTTP, 로컬 효과 파일을 사용했다. 외부 송신을
사용하지 않았다. 8개 상태의 저장 직전/직후 제어자 사망을 단위 시험과 실제 프로세스
시험으로 검사했다. 동일 요청 재전달, 접수/drain 경쟁, 느린 현역·관측 불능, 실제 워커
사망과 고아 도구 회수, 타임아웃 이후 도구 지속, 취소 전/후 실제 종료, PID 재사용,
포트 점유, 오래된 generation, forwarded 위조, 문법 손상, manifest 변경, RED의
부팅 실패→원래 코드 복원→재부팅을 검증한다. 강제 중단 원장 기록은 실제 사망 확인 뒤다.

실제 Electron 바이너리와 `backend-process.js`로 숨은 창을 생성·전체 닫기·즉시 재실행을
두 번 수행했다. 각 회차 약 3.3초, 종료 상태 STOPPED, 재실행 때 generation 변경을 확인했다.
이 수치는 가벼운 시험 서버의 생명주기이며 운영 모델 콜드 로드나 사용자 체감 SLA가 아니다.
검증 확정 기록:

- `.venv/bin/python3 -m pytest backend/ -q -o addopts=''`: **3,859 passed, 1 skipped**,
  248.89초. 기존 필수 회귀(quiescent/preflight/RED turn-cut/worker/chat/remote)를 포함한다.
  `/tmp/restart-r1-full-backend-verified.log`에 원시 출력이 있다.
- 실제 프로세스 장애 시험 `test_restart_process.py`: **20개 통과**. 단위 상태 저장
  장애 주입과 실행 수명/취소/접수 경쟁 시험도 전체 회귀에 포함했다.
- `scripts/verify_restart_electron.py`: 실제 Electron 전체 창 닫기·즉시 재시작 2회 통과,
  최종 실행 3.375초/3.347초, 각 STOPPED 확인. `/tmp/restart-electron-verification.log`.
- `npx tsc -p tsconfig.app.json`, `npm run build`: 통과. 기존 Node/Vite 버전 및 chunk 크기
  경고는 남으며 빌드 실패는 없었다. `/tmp/restart-frontend-build-final.log`.
- Android 번들 재생성/검사, `build_ibl_nodes.py --check`, 층·이벤트 루프·동시성·Windows
  정적 검사·1500줄·은퇴 계약 검사 통과. 신규 git 추적 모듈을 반영하는 문서 마커도
  빌더로 재생성했다.
- 마지막 커밋 관문이 RED/repair staging의 안전 대상 목록 불일치를 검출했다. 새 제어
  모듈을 양쪽에 동기화한 뒤 `red_safety_selftest.py` **30개 통과**, 관련 staging/제어자
  회귀 **29개가 통과**했다. 관문을 우회하지 않았다.

정본 운영 인계도 수행했다. 기존 keeper·리로더를 출생 신원으로 채택하여 종료하고 새 제어자와
단일 현역으로 전환했다. 인계 전 `/runtime/status`는 ready/known, 에피소드 0개이나
실행 root 1개였다. 인계 후 명시적인 일반 재기동을 한 번 측정했다(강제 정책 없음).
요청 후 CHECKING 0.158초, DRAINING 1.537초, STOPPING 19.870초, STARTING 24.740초,
새 ACTIVE 27.461초를 관측했다. 최종 결과 `restarted`, generation 변경, ready/known,
`effect_unknown=false`였다. drain 상태에서 실제 작업이 끝나기까지 약 18.3초를 기다렸다.
이는 50ms 간격의 제어 상태 관측이며 HTTP 클라이언트의 정확한 접수 불가 시간 측정은 아니다.
새 세대의 유한 부팅 작업은 별도 finalizer로 계속 관측한다. 원시 계측은 로컬
`outputs/restart_r1_live_verification.json`이며 제어 비밀은 포함하지 않는다.

R2 후보 부작용 시험과 후보 설정 손상 시험은 후보 자체를 만들지 않았으므로 이번 범위에서
제외한다. 대신 R1 새 현역의 문법 손상·부팅 실패·RED 복구를 시험했다. 가변 checkout의
manifest를 여러 전이 경계에서 검사하지만 불변 코드 산출물/이전 버전 보관은 R2다.
따라서 일반 파일 편집의 부팅 실패는 호환 백업이 없으면 FAILED로 남긴다. RED 백업도
제3자 편집이 끼었거나 전체 이전 digest와 다르면 자동 복구하지 않는다. 코드 복원은 이미
발생한 DB/외부 효과의 롤백을 뜻하지 않는다.

짧게 생성되어 추적 전에 부모에서 분리된 임의 외부 프로세스까지 완전한 OS 격리를
보장하지 않는다. 실제 발견한 도구 신원은 보존하지만 OS job/container 수준 격리는 남은 조건이다.
Windows·패키징 배포·실제 폰은 이번 맥에서 실행 시험하지 않았다. OS 정적 검사와 Android
번들 재생성을 수행하며 폰에는 데스크탑 제어 모듈을 넣지 않는다. R2/R3 및 안정 앞단,
두 세대 DB 동시 쓰기, 후보 메모리 한도는 구현하지 않았다.

제어자 자체가 사망하면 다음 앱 시작 또는 `api.py start`가 영속 상태를 재채택한다.
OS 자동 시작 서비스는 이번에 추가하지 않았다. 워커 교체는 제어자 프로세스의 이미
import한 코드를 갱신하지 않으므로, 제어자 코드 자체를 바꾼 뒤에는 전체 앱 종료·재실행이
필요하다. R1은 이 제한을 별도의 경쟁 keeper로 숨기지 않는다.

#### 제어자 무음 사망의 가시화와 회복 (2026-10-26 개정)

실측: 제어자 pid 39960(10-25 17:55 출생)이 10-26 06:40:04 ACTIVE 관측 저장 직후 사라졌다.
`Controller.run`의 tick 루프는 예외를 삼키므로 코드 안에서 흔적 없이 루프를 빠져나갈 길은
없고, 그 시각에 세션 도구 호출·스케줄 작업·메모리 압박 이벤트도 없었다. 남은 것은 신호에
의한 외부 종료(SIGHUP 류는 기본 동작이 무음 종료다)인데, 제어자는 종료 기록·감시자·고정된
stdout 목적지가 모두 없어서 어느 쪽인지 지문이 남지 않았다. 워커는 `start_new_session`으로
떠 있어 살아남았고, 그래서 파일 변경 요청과 `restart --wait` 요청이 5시간 접수함에 머물렀다.
런처가 띄운 제어자는 10-24 16:29에 다른 보유자에게 owner.lock을 양보하고 0으로 끝났으며 런처는
그 뒤 다시 보지 않았다.

수리는 세 겹이며 "자기 죽음 이후 단계를 자기 계획에 넣지 않는다"를 지킨다.

- 기록: 제어자가 `data/restart_control/controller.log`에 시작(이전 제어자 생존·상태 나이·stdout
  목적지)·잠금 양보·tick 예외(traceback)·신호·종료 사유를 직접 쓴다(2MB 회전). stdout 쓰기
  실패는 제어자를 죽이지 않는다. SIGHUP은 기록하고 무시한다(시작한 터미널·세션보다 오래 산다).
  옛 `controller_stdout.log`는 아무도 쓰지 않던 빈 파일이라 없앴다. 조종실 '시스템 로그'에서
  `제어자` 로 읽는다.
- 탐지: `restart_process.controller_presence`가 pid+출생시각으로 제어자 생존을 판정한다
  (`controller_alive | controller_missing | stopped | unknown`). `api.py status`는 첫 줄에
  이 판정을 말하고 부재면 3으로 끝난다. 워커의 `/health`가 `restart_controller` 로 같은 판정을
  싣고, 조종실 '시스템 상태' 줄은 `controller_missing`일 때만 "제어자 부재" 경고등을 켠다.
- 회복: 런처(`backend-process.js ensureKeeper`)가 15초마다 state.json·pid 생존·의도적 종료
  표식만 보고 부재(pid 사망, 또는 ACTIVE가 3분째 저장 없음=pid 재사용 의심)면 같은
  `api.py start`를 띄운다. start는 보유자가 있으면 양보하므로 멱등이고, STOPPED·의도적 종료
  표식에서는 아무것도 하지 않는다(종료 뒤 부활 금지). 되살린 제어자는 새 세대를 만들지 않고
  ACTIVE 상태를 입양한 뒤 대기 요청을 처리한다. 세션 셸에서 띄운 제어자에는 런처 감시만이
  죽음을 넘어 살아 있는 프로세스다. 워커가 자기 감독자를 띄우는 길은 택하지 않았다 — 그 자식은
  워커의 process_tree에 잡혀 다음 STOPPING에서 함께 죽는다.

회귀: `test_restart_process.py::test_real_controller_killed_pending_request_is_served_after_revival`
(SIGKILL → 판정 부재 → 대기 요청 미처리 확인 → start 로 입양 → 요청 처리·로그 확인),
`test_restart_controller.py`의 로그/판정 단위 시험, `frontend/electron/controller-watch.test.mjs`
(런처 판정 함수).


## 자기수리의 적용 후 인계

수리 그랜트 턴은 write/edit로 격리 작성 후 같은 턴에서 검증·수정하고 apply로
반영을 요청한다. backend 적용 예약 뒤 현재 턴을 닫고 활성 검증·커밋을 인계한다.
미정리 세션 원장만으로 현재 정본의 기능 부재를 판정하지 않는다. `red_report`의
공통 파일 비교를 회상·상태 조회·종료 로그가 사용한다. 격리 내용과 같음, 시작 원본과
같음, 정본 별도 변경, 확인 불가를 구분하며 내용 일치를 적용 영수증·활성화·커밋으로
간주하지 않는다. 오래된 예약은 수행자·영수증 재확인 대상이다. 조회는 세션이나 파일을
자동 적용·폐기하지 않는다.

적용 예약은 작업·예약 시각·준비 판정 지문으로 식별한다. 예약자가 요청 ID를 담은 예약 파일과
세션을 각각 원자적으로 저장한 뒤 수행자를 시작하며, 수행자는 기다린 옛 잡을 다시 쓰지 않는다.
취소·재예약·완료를 확인하면 인계를 끝내고, 제어자도 검사·drain·실제 적용에서 요청의
판본을 대조한다. 따라서 이미 큐에 들어간 옛 요청이 같은 경로의 새 예약을 실행하지 않는다.
에피소드 5541의 재예약 경쟁은 `test_red_apply.py`와 `test_restart_controller.py`가 재현한다.

2026-10-02: 에피소드 4235·4237에서 실행 응답과 적용 예약이 과제 종료로 처리되고, 평가의 증거 부족과 적용 후 실패가 재개로 연결되지 않았다. 현재 사용자 출처의 실제 수리 실행은 `repair_continuation` 원장에 원래 요청·기준·응답·증거 위치·격리 경로를 저장한다. 예약은 `PENDING_APPLY`, 대화 DB 작업은 `waiting`이며 완료·성공 학습으로 처리하지 않는다. 원장 없는 과거 예약을 소급 실행하지 않는다.

`api_runtime`의 인증된 activate 통지 뒤 `api_repair_continuation`이 제어자의 최종 영수증을 확인한다. 적용 검증 중에는 실행하지 않는다. 같은 프로젝트·에이전트의 기존 인지 파이프라인으로 돌아가며, 사용자가 맡긴 범위와 REPAIR 출처를 이어받는다. 재개는 새 사용자 메시지를 만들지 않고 기존 대화에 결과를 저장한다. 부모 task와 재개 task가 연결된다. 적용 성공도 남은 사용자 기준의 검증을 거쳐야 전체 완료다.

파일 잠금과 runtime root lease로 중복 실행·재기동 경합을 막는다. 프로세스가 죽으면 같은 재개 task 식별자로 현재 파일·커밋·예약 상태를 대조한 뒤 이어간다. 자식 적용 예약을 만든 부모는 다시 실행하지 않는다. 취소 표식은 실행 잠금과 독립적이며 기존 에이전트/프로젝트 중단에서 기록한다. 취소된 과제는 자동 재개하지 않는다.

롤백 후에도 원래 검증의 종료 코드·출력을 잡, 후속 보고, 결과 원장에 보존한다. 같은 실패 3회 연속 또는 적용 후 보완 8회를 넘으면 증거와 구체적인 이유를 남겨 `blocked`로 보고한다. 실제 결함·기준 충돌·외부 차단은 미완료로 남긴다. 평가 서비스 실패는 아래의 평가 대기로 구분한다. 이 한도는 새로운 기능이나 전체 재작성을 반복하도록 허용하는 예산이 아니다.

최종 평가가 `UNKNOWN_REASON: evidence`를 반환하면 기존 실행자에게 누락 증거 회수/빠진 검사만 한 번 맡긴다. 감독의 evidence 호출로 회수한 원문은 재평가에 직접 첨부해 같은 발췌에서 다시 사라지지 않게 한다. 기준 충돌·외부 조건 차단·판정 파싱 실패에는 증거 보완을 맹목적으로 실행하지 않는다.

회귀: `backend/test_repair_continuation.py` 및 기존 최종 평가·감독·재기동·작업 수명 검사. 실제 모델을 통한 UI 번역 작업의 재실행 시간/성공률은 이 회귀의 검증 범위가 아니다.

검증 기록: 새 인계 회귀 24개, 실제 재기동/프로세스 장애 검사 23개 통과. 일반 종합 회귀는 8,273 통과·24 실패·4 오류·4 건너뜀·system 95 제외였고, 실패/오류 28개를 브라우저·LibreOffice·loopback 허용 환경에서 재검사해 26개가 통과했다. 남은 `test_render_core` 2개는 기존 영어 UI의 추가 script와 단일 script를 가정하는 검사 간 불일치이며 관련 소스는 이번 수정에서 변경하지 않았다. 전체 종합 회귀 통과로 기록하지 않는다.


2026-10-02 후속: 에피소드 4238~4241에서 재개마다 의식을 다시 호출하고, 마지막 의식의 180초 시간 초과가 최종 평가까지 껐다. 재개는 새 사용자 요청이 아니라 같은 작업의 다음 단계다. 승인 출처·행위자·목표·재개 ID를 대조한 후 저장된 framing/criteria를 복원하며 연상·분류·초기 의식 호출을 반복하지 않는다. 과제 목표가 외부에서 변경되면 기존 기준을 조용히 덮어쓰지 않는다. 실행 중 전제 변경은 기존 reframe 경로를 사용한다.

- 적용 결과에 따라 `repair_apply` 또는 `verify_remaining`에서 시작한다. 롤백이면 기존 격리본의 소유권을 후속 구간으로 넘겨 변경과 설치 의존성을 유지한다. 기존 동기화·드리프트 검사는 유지하며, 이전 세션의 청소가 후속 격리본을 삭제하지 않는다.
- `verify_cmd`는 활성화 전 읽기·부팅 검사다. `active_verify_cmd`는 ACTIVE 뒤 기능 검사·커밋을 맡는다. 후자의 실패는 `repair_active`로 넘기며 정상 부팅 코드를 자동 롤백하지 않는다. 명령 실행 전 상태를 영속화하고, 실행 후 영수증 전에 죽으면 무조건 재실행하지 않고 실제 상태를 대조한다. 리로드 없는 즉시 적용은 명령이 자동 실행되지 않았음을 반환한다.
- 검증 출력 원문은 `repair_check_outputs`에 보존하고 요약에는 앞뒤와 원문 경로를 넣는다. 작업 인계 프롬프트에는 중복된 적용/검증 원문 대신 단계·요약·증거 경로를 싣는다.
- 평가 호출 직전 응답 버전·기준·도구 증거·파일 지문·공개 대기열·보완 횟수를 저장한다. 빈 응답·형식 오류·평가 서비스 예외는 `PENDING_REVIEW`이며 구현은 재실행하지 않는다. 60초, 300초 후 평가만 재시도하고 3회 실패하면 평가 대기를 유지한 채 자동 호출을 멈춘다. 명시적인 UNKNOWN(기준 충돌·외부 차단)은 서비스 장애로 재시도하지 않는다.
- 검수 재개는 저장된 증거에서 시작하며, 응답·구현/산출 파일·전달 지문이 바뀌면 이전 증거로 승인하지 않는다. 취소는 평가 대기에도 적용되고 새 사용자 메시지를 만들지 않는다. 실패/완료 상태와 에피소드 평가 상태를 구분해 기록한다.

회귀는 `backend/test_repair_task_state.py`에 포함한다. 실제 모델 실행 시간의 개선은 별도 관측 대상이며, 이 변경이 이미 끝난 에피소드나 blocked 작업을 소급 실행하지 않는다.

### 문서앱 에피소드 4251·4253~4257의 경계 수리

승인된 수리의 파일 쓰기·편집·복사·이동·삭제는 설치된 패키지의 실행 소스와
`ibl_actions.yaml`·`tool.json`·`package.json`, `data/ibl_nodes_src` 선언도 기존 코드와
같은 격리 세션에 적재한다. 일반 패키지 편집의 권한 규칙과 사용자 데이터는 그대로다.
패키지·사전 수리의 격리를 확보하지 못하면 라이브 쓰기로 후퇴하지 않는다.
패키지·사전만 바꾼 세션도 턴 종료 후 제어자가 적용하며 백업·복구 대상에 포함한다.
임의 셸이나 별도 도구의 모든 파일 쓰기를 가로채는 보편 트랜잭션은 아니다.

재시작 접수 차단 중 `/ibl/supervision`·`/ibl/supervision/boundary`와 프로젝트의
`cancel_all`·`stop_all`은 기존 제어 경로를 유지한다. 감독 요청은 기존 agent/task와
역할·예산 검사를 그대로 통과해야 하며 새 IBL 실행은 기존 부모 실행 자격이 필요하다.
활성 검사 도중 취소된 수리는 검사 후 모델 실행으로 넘어가지 않는다.

활성화 전 검사의 기본 상한은 180초, 활성화 후 기능 검사·커밋은 별도 1800초다
(`RED_APPLY_VERIFY_TIMEOUT_S`, `RED_ACTIVE_VERIFY_TIMEOUT_S`). 둘 다 유한하며,
시간 초과의 stdout/stderr와 전체 마스킹 출력을 검사 영수증에 보존한다.
활성 검사는 명령 시작 전 영수증 경로·명령 지문을 인계 원장에 저장하고 결과 영수증을
원장 완료 갱신보다 먼저 저장한다. 그 사이 프로세스가 죽으면 같은 경로·명령의 영수증을
회수해 검사·커밋을 반복하지 않는다. 영수증이 없거나 명령이 다르면 미확정 상태를 유지한다.
검사 영수증은 과거 실행의 증거이며 현재 소스의 재검증을 대신하지 않는다. 인계에는
기존 관문 결과·원문 경로를 간결하게 전달하고 변경된 코드·입력·의존성과 남은 기준을
확인하게 한다. 별도 AI 호출이나 포괄적인 검증 캐시는 추가하지 않는다.

회귀 위치: `backend/test_repair_bundle_recovery.py`. 실제 모델을 사용한 문서앱 재개 및
전체 토큰·완료 시간의 전후 비교는 이번 수리의 검증 범위가 아니다.

검증 기록: 백엔드 전수 8,498 통과·2 실패·4 건너뜀(1,046.18초).
실패는 이번 변경 전부터 기록된 `test_render_core` 2개의 단일 script 가정 불일치다.
해당 런처·시험 소스는 변경하지 않았다. 전수 통과로 기록하지 않는다.
관련 경계 회귀 179개와 최종 파일 도구 회귀 13개, 자기수정 안전장치 30개 통과.
직접 실행도 새 회귀 12개를 수집해 통과했다. 활성 검사 기본 상한은 이 전수 실측을
수용하는 30분으로 정하며, 인계 증거가 있는 검사를 무조건 반복하라는 뜻은 아니다.
상한 조정 뒤 수리 인계·새 회귀·단일 러너 검사 57개도 통과했다.

## 10. R2 이행 (2026-10-27)

§4 의 코드/data root 분리·불변 산출물·후보 준비·활성화 실패 시 현역 유지/복구는 봉인 세대(`generation_store`)로
구현했다. 정본 설계·완료 조건·인수 결과는 [자기수리 전체 구조 재설계](SELF_REPAIR_SYSTEM_REDESIGN_2026_10_27.md) §11.
R3(두 세대 동시 사용자 처리)은 그대로 미착수다.
