# 몸 변화 회상·각인 — [self:body]

내 몸(indiebizOS 저장소)의 파일들이 **언제 어디서 생기고, 바뀌고, 옮겨졌는지**를 git 원장에서 읽고(회상 6종), 고친 경로를 원장에 기록하는(각인 `commit`) 어휘. `commit` 이 유일한 쓰기 굴절이다 — 개서(amend/rebase)와 전파(push)는 낱말이 없다.

배경: 2026-08-05 백엔드 층 분리 같은 "몸 개조"가 회상 불가능해, 몸을 만지는 도구의 낡은 가정이 몇 주씩 잠복했다(grep 방언 사건). 몸이 바뀌면 몸에 대한 가정이 깨진다 — 변화 자체가 연상 가능한 기억이어야 한다. 각인(2026-08-27)은 그 대칭: 몸을 고친 턴이 제 손으로 결말을 원장에 남긴다.

## 구성요소 수명 — 어휘·스크립트·관용구

수명 원장과 함수 실행 관측은 실행 프로세스의 데이터 소유 위치를 따른다. 격리 시험 자식은 별도 데이터 위치를 사용하므로 그 관측은 운영 기록과 섞이지 않는다.

파일의 git 이력과 기능 검증 기록은 다르다. 공통 수명 원장은 기존 등록 스크립트로 조회한다.

```ibl
[self:script]{id:"구성요소수명", args:{op:"list", key:"action:sense:search"}}
[self:script]{id:"구성요소수명", args:{op:"list", kind:"script", status:"stale", limit:20}}
[self:script]{id:"구성요소수명", args:{op:"history", key:"action:sense:search", limit:20}}
```

`list`는 현재 정의를 관측한 뒤 `items`를 반환한다. `key`는 목록에서 선택한다:
어휘 `action:노드:액션`, 스크립트 `script:등록ID`, 관용구는 DB 행·저장 워크플로우·배포 정의의
출처별 key를 사용하므로 같은 별칭을 합치지 않는다. `next_cursor`가 있으면 같은 조건과
`after:next_cursor`로 계속 읽는다. 전체 수는 `total`, 요약은 `summary`다.

| 칸 | 의미 |
|---|---|
| `created_at` | 확인 가능한 생성일. 과거 어휘·옛 등록 스크립트는 모르면 null |
| `first_observed_at` | 이 원장이 처음 본 시각. 생성일 대용이 아님 |
| `implementation_changed_at` | 자체 정의·구현의 변경을 마지막으로 관측한 시각 |
| `dependencies_changed_at` | 공통 코드·호출 가능 영역의 변경을 마지막으로 관측한 시각 |
| `last_checked_at` / `last_verified_at` | 마지막 검증 시도 / 마지막 성공 판정 시각. 과거 판정도 보존 |
| `last_repaired_at` | 결함·근거를 명시한 마지막 수리 기록. 수리가 검증을 대신하지 않음 |
| `last_execution` | 기존 실사용 로그 또는 도입 후 관용구 실행 기록. 검증일을 갱신하지 않음 |

원장의 새 시각은 시간대가 있는 UTC ISO 값이다. 기존 실행 로그·옛 로컬 날짜의 시간대를 추정하지 않는다.
변경일은 **관측 시각**이며 정확한 편집 순간은 그보다 앞일 수 있다. 같은 본문을 다시 관측하거나
실행·등록 날짜만 갱신해도 구현 변경일이 움직이지 않는다. 새 스크립트의 생성일은 재등록해도 유지한다.

검증은 목록에서 받은 **현재 `revision`**과 검사 범위·결과·근거를 함께 기록한다. 검사 전에
revision을 확보하고, 실제 검사를 끝낸 뒤 같은 값을 제출한다. 중간에 구현이 바뀌면 거절된다.

```ibl
[self:script]{id:"구성요소수명", args:{op:"verify", key:$대상키, expected_revision:$검사전버전,
  scope:"뉴스 days·부분 실패 회귀", outcome:"passed", evidence:$검사결과파일}}
[self:script]{id:"구성요소수명", args:{op:"repair", key:$대상키, expected_revision:$현재버전,
  reason:"기간 필터 이전의 개수 제한 수정", evidence:$수리커밋}}
```

`verify.outcome`은 `passed` 또는 `failed`. 결과 파일·실호출 기록·커밋 등 `evidence`와
`scope`는 필수이며, **기록 도구 자체가 검사를 실행하거나 근거의 내용을 입증하지 않는다**.
수리 후에는 해당 버전으로 검증을 다시 남긴다. 같은 범위의 최신 실패가 옛 성공을 덮고,
서로 다른 범위의 판정은 따로 보존한다. `current`는 그 범위가 현재 지문과 맞는다는 뜻이다.
이전 지문이거나 수리보다 앞선 검증은 `stale`, 현재 범위에 실패가 있으면 `failed`, 기록이 없으면
`unverified`. 일부 범위만 검사한 것을 전체 기능 검증으로 확대하지 않는다.

지문은 어휘 선언·소유 패키지 코드/스키마·공통 backend/API 설정을 포함한다. 스크립트와 관용구는
동적 호출을 놓치지 않도록 로컬 스크립트·이름 붙은 관용구·몸 코드를 보수적으로 묶으므로,
실제 영향이 없는 의존 변경도 재검증 대상으로 표시될 수 있다. 환경변수, 외부 API 상태,
설치된 라이브러리 바이너리, 원격 몸과 실행 중 프로세스의 로드 상태는 지문 밖이다.
오래된 검증과 현재 외부 서비스의 정상 동작도 별개이므로 실호출 검증은 범위에 명시한다.

정본은 `data/capability_history.db`(런타임 원장), 구현은 `capability_history`·`capability_inventory`·
`capability_age`다. 조회 시 동기화하고 기존 유지보수 번들에서도 하루 간격으로 관측한다.
자동 검증·수리·삭제·은퇴는 하지 않는다. 과거 `path_audited`, 용례 검토일, `updated_at`,
관용구 개정일은 `metadata.legacy_*`로 보여주며 새 기능 검증·수리 기록으로 승격하지 않는다.

## op 7종

| op | 무엇 | 주요 파라미터 |
|----|------|--------------|
| `changes` (기본) | 최근 **파일 단위** 변화 — 미커밋 작업분 포함 | `days`(기본 7) · `path`(스코프) · `limit` |
| `log` | **커밋 단위** 이력 — "무슨 일을 했나" | `days` · `path` · `limit` |
| `file` | **한 파일의 일생** — 생성·수정·이동을 `--follow` 로 관통 | `path`(필수) · `limit` |
| `writes` | **런타임 쓰기 원장** — git 밖 층(data/·outputs/)의 쓰기를 행위자(agent·task·출처)와 함께 | `days` · `path` · `limit` |
| `trajectory` | **실행 기록** — 종료 목록·과거 요청 검색·핵심 사건·통합 조회·원문 | `query` · `view` · `episode_id` · `limit` · `cursor` · `source_ref` · `offset` |
| `diff` | **실제 바뀐 줄** — 파일별 items(추가·삭제·diff 본문). 기본=미커밋 작업분(HEAD 대비) | `commit`(한 커밋) · `ref`(구간 ref..HEAD) · `path` · `lines`(파일당 본문 줄, 기본 200) · `limit`(파일 수, 기본 50) |
| `commit` | **각인** — 지정한 경로의 현재 상태만 원장에 기록 (유일한 쓰기 굴절) | `message`(필수) · `paths`(필수, 1개 이상) |

```
[self:body]{}                                          # 최근 7일 몸 변화
[self:body]{days: 30, path: "backend/cognition"}       # 인지층 한 달 변화
[self:body]{op: "log", days: 7}                        # 이번 주 커밋들
[self:body]{op: "file", path: "backend/ibl/ibl_v2_parser.py"}  # 이 파일 일생 (이동 포함)
[self:body]{op: "diff", path: "backend/ibl"}             # 지금 미커밋 변경의 실제 줄
[self:body]{op: "diff", commit: "a8fd28b", lines: 60}   # 그 커밋이 바꾼 줄
[self:body]{op: "diff", ref: "HEAD~3"}                  # 최근 3커밋 구간
```

## 통화·조합

items 행: changes=`{파일, 상태, 영역, 시각, 요지, 커밋}` (이동이면 `이전경로` 동반) / log=`{커밋, 시각, 요지, 파일수}` / file=changes 와 동형. `영역` 열=층(backend/cognition, data/packages 등) — 집계 축.

```
[self:body]{days: 30, limit: 1000} >> [table:groupby]{by: "영역"}     # 층별 변경 분포
[self:body]{days: 7} >> [table:filter]{where:($r)=>$r.상태 == "이동"}          # 최근 이사한 파일만
[self:body]{op: "log", days: 7} >> [table:take]{n: 5}
```

```
[self:body]{op: "writes", days: 2}                     # 최근 이틀 런타임 쓰기 — 누가 뭘 썼나
[self:body]{op: "writes", path: "data"} >> [table:groupby]{by: "행위자"}
[self:body]{op: "trajectory"}                          # 가장 최근 종료된 실사용 실행의 핵심 사건
[self:body]{op: "trajectory", episode_id: 123}         # 특정 주행 — run_id·task_id도 가능(셋 중 하나)
```

## 최근 에피소드 분석

DB 파일·스키마를 찾을 필요 없이 같은 `trajectory`에서 목록과 원문을 연결한다.

```ibl
[self:body]{op:"trajectory",view:"episodes",limit:5}
[self:body]{op:"trajectory",view:"search",query:"작업명 또는 대상",limit:5}
[self:body]{op:"trajectory",view:"trace",episode_id:123,limit:5}
```

- `episodes`는 최근 **시작 순서**의 종료된 실사용 목록이다. 진행 중인 현재 분석 턴과 시험 기록을 제외한다. `episode_id`, 요청 미리보기, 에이전트, 시간·라운드·평가값과 `trace_args`를 반환한다. 종료는 성공을 뜻하지 않는다. 목록의 에이전트 이름을 프로젝트 이름으로 추정하지 않는다.
- `events`(기본)는 기존 hash/ref 사건 목록이다. 식별자 없이 호출하면 최근 종료된 실행을 고르고, 진행 중 실행은 `episode_id`·`run_id`·`task_id` 중 하나로 지정한다.
- `trace`의 `items`는 원장별 관측 행이다. 같은 사건의 여러 관측은 `observation_of`·`supervision_observation`으로 연결되며 페이지 크기에 따라 행을 접지 않는다. 반복된 실제 관측을 내용이 같다는 이유로 제거하지 않는다.
- `trace`는 기존 실행 통합 조회를 연결한다. `items`는 사건이고, `identity`·`state`·`usage`·`sources`·`diagnostics`·`links`를 함께 반환한다. 그 실행에 문제공간차트가 남아 있으면 첫 쪽의 `path`에 줄인 글(닿은 곳·길의 상태·마지막 지도·지나온 걸음의 머리)이 실린다. 전문은 `links.documents`의 "문제공간차트"다. `next_cursor`가 있으면 **같은 episode_id**와 `cursor`로 계속 읽는다. `usage`는 페이지까지의 누계이므로 페이지별 값을 합산하지 않는다. 원장 누락·부분성은 그대로 보존한다.
- 현재 대화에서 앞선 작업의 `task_id`만 알면 첫 `view:"trace"` 조회에 그 값을 쓸 수 있다. 같은 대화 소유자의 보이는 완료 턴에서 에피소드가 하나로 확인되면 해당 `episode_id`를 돌려준다. 문서와 다음 페이지는 그 번호로 연다. 주행기록 화면에서는 길의 상태에 있는 걸음 번호를 눌러 같은 판본의 관측·판단·다음을 읽는다.
- JSONL 원장의 `sources`에는 결과 행과 별도로 `scanned_bytes`·`scan_budget`·`stop_reason`·`scan_complete`가 있다. `end`만 스캔 완료이며, `scan_budget`/`time_budget`의 빈 페이지는 자료 없음의 증명이 아니다. 같은 커서로 이어 읽는다. 실행 세대의 옛 증거 주소는 같은 몸의 정본 저장소와 작업 신원으로 해소하며, 원문 검수·해시와 열람 권한을 그대로 검사한다.
- 전건 감사는 한 IBL 반복문에서 같은 `episode_id`와 `next_cursor`를 이어 읽는다. 사건이 없는 페이지도 다음 커서가 있으면 계속 읽는다. `items`와 `links.evidence`는 페이지별로 누적하고, `usage`와 `state.goal_evaluations`는 마지막 누계를 사용한다. `state.assessment`는 실행 상태의 관측 판정이며 목표 달성 평가는 `goal_evaluations`에 있다. 상세 원문은 실패 원인을 확인하는 데 필요한 문서만 읽는다.
- `links.documents`의 `episode … log`는 실행 로그, `supervision response`·과거 과제의 `pursuit response`나 `links.evidence`의 `response`는 기록된 응답이다. `task result`는 저장된 작업 결과이며 짧은 발췌일 수 있다. 없는 응답을 주변 대화나 시각으로 추정하지 않는다. 사건의 `source_ref`와 문서의 `source_ref`는 용도가 다르다.

읽을 문서의 `source_ref`를 받아 다음처럼 호출한다(아래 참조는 실제 반환값으로 교체).

```ibl
[self:body]{op:"trajectory",view:"document",episode_id:123,source_ref:"반환된 문서 source_ref",offset:0,limit:12000}
```

`next_offset`·`next_cursor`가 있으면 둘 다 다음 호출에 전달한다. 참조는 해당 실행에 묶이며 재기동·만료 뒤에는 `trace`에서 다시 얻는다. `episodes` limit은 행 수(기본 10·상한 100), `trace`는 원장별 페이지 크기(기본 5·상한 100), `document`는 문자 수(기본·상한 12000)다. 전체 사건을 재열람하기 전에 필요한 로그·응답 문서부터 선택한다.

## 각인 (commit) — 수리의 마무리

봉인 세대의 원천(backend·scripts·도구 패키지·어휘 원천)을 고친 턴은 `[self:patch]{op:"apply"}`가 빌더·이 각인·세대 교체까지 한 번에 한다([수리 교훈](repair_lessons.md)). 아래의 직접 `commit`은 그 밖의 경로(스크립트·가이드·문서 등)를 원장에 남길 때 쓴다.

<!-- example:body_commit -->
```ibl
[self:body]{op: "diff", path: "backend/ibl"}                       # 먼저 무엇이 바뀌었나 본다
[self:body]{op: "commit", message: "파서 escape 수리", paths: ["backend/ibl/ibl_v2_parser.py"]}
```

- **paths 필수** — "전부 커밋"이라는 굴절은 없다. 동시 세션이 같은 저장소를 쓰므로, 각인은 언제나 자기가 만진 경로를 이름으로 부른다. 신규·수정·삭제 모두 경로로 지정.
- **message 필수·원문 보존** — 이 요지가 `log` op 의 회상 단위가 된다. 서명·꼬리표를 덧붙이지 않는다.
- **관문 통과 필요** — 그 클론에 설치된 pre-commit 이 그대로 돈다. 거부되면 커밋되지 않고 거부문이 봉투에 실려 온다(수리하고 다시).
- **공유 인덱스 불가침** — 임시 인덱스로 조립하므로 다른 세션이 스테이징해 둔 것을 만지지도, 함께 커밋하지도 않는다.
- **저자 = 그 클론의 git config** — 미설정이면 설정 안내로 거절(누구의 몸이든 그 주인이 저자다).
- 개서(amend/rebase/reset)·전파(push)는 낱말이 없다 — 잘못 각인했으면 후속 커밋으로 고치고, 전파는 사람 손으로.

## 함정·경계

- **★`writes`=부분 기록**: 쓰기 관문(safe_store·`[self:write]`·`[self:ledger]` 원자 쓰기 — 관문 이름은 `gate` 열, 원장 쓰기는 `self_ledger`)을 지난 쓰기만 원장(`data/write_ledger.jsonl`)에 남는다 — 핸들러가 직접 open() 으로 쓰면 원리적으로 미기록. 결과 text 가 이 부분성을 항상 광고한다. 코드 층 전수는 `changes`(git)가 정답. `작업`(task_id)과 `run`(run_id) → 주행기록·`trajectory_event`와 조인하면 "어떤 요청의 몇 번째 사건이 이 파일을 바꿨나"까지 추정 없이 닫힌다.
- **`trajectory` 식별자**: events는 `run_id`·`episode_id`·`task_id` 중 하나만 준다. 생략하면 최근 종료된 실사용 episode. 여러 개를 섞으면 거절한다. events의 `limit` 절단은 시작과 끝을 반씩 보존한다. trace/document는 `episode_id`를 사용하며, 문서·페이지 재조회 때는 ID 생략을 거절한다.
- **pc_only** — 폰 몸엔 git 이 없다. git 저장소 밖이면 정직 거절(빈 결과 아님).
- `file` op 의 미추적 파일=이력 0 이 정상("아직 커밋된 적 없음"으로 구분 보고). 경로 오타와 구분됨.
- `limit` 상한 1000 — 초과 요청은 **신고 후** 상한 적용(침묵 클램프 아님). `truncated`/`total` 로 절단 정직 신고.
- 여섯 조회의 `limit` 행 선택은 `truncations.scope: selection`과 전체 수·보존 수로 구분한다. 요청한 표본은 정상 결과이며 원천 수집 실패(`PARTIAL_SOURCE`)와 다르다. 생략된 사건·파일까지 읽었다는 뜻은 아니다.
- 미커밋 행은 `상태: "미커밋"`, 시각·커밋 빈값 — 시각 정렬 시 유의.
- **경계**: 시스템의 *현재 상태*(CPU·디스크)는 `[sense:host]`, 실행 기록과 파일 변화는 `[self:body]`다. trajectory의 events는 hash/ref 원장이고 trace/document는 기존 원문 저장소의 읽기 연결이다. 새 기억이나 별도 원장을 만들지 않는다. 파일 *내용*은 `[self:read]`, 파일 *찾기*는 `file_find`.

검색은 보존된 실사용 요청 전체에서 찾는다. 회상 줄은 당시 요청의 발췌다.
대상의 이름처럼 원장에 드문 낱말은 하나만 겹쳐도 찾고, 흔한 낱말만 겹친 요청은 내지 않는다.
찾는 곳은 요청문이다. 실행 결과에만 등장한 대상은 `empty`여도 다룬 적이 있을 수 있다.
결과의 `trace_args`로 당시 기록을 열고, 작업 결과를 확인할 때는 그 기록의 원문 참조를 쓴다.
‘요청 요약만 남음’이면 상세가 만료된 사건이다. `indexing`(벡터 준비 중)과 `partial`(의미 검색 장애)은
낱말 검색을 계속 제공한다. `coverage`가 `lexical+partial_semantic`이면 이미 준비된 요청의 의미 검색 결과도 포함한다. `empty`는 검색 완료 후 일치가 0건이라는 뜻이다.

주행기록에서 걸음 번호를 열고 **이 걸음의 답장 참조 복사**를 누른다. 원래 대화에 참조를 한 줄로 붙이고 다음 줄에 답을 쓴다. 실행자는 그 대화에 남은 해당 판본의 걸음 하나를 당시의 판단으로 읽는다. 같은 번호여도 다른 대화·되감은 턴·만료된 원문으로 연결되지 않는다.
