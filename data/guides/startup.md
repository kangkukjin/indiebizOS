# 정부 창업·중소기업 지원사업 공고 찾기

정부가 공고한 창업·R&D·정책자금 사업을 찾을 때 쓴다. AI 분야 지원사업과 공모전을 모아 직전 호에서 달라진 점까지 보고하려면 [ai_startup_report.md](ai_startup_report.md)를 연다.

## 공고 검색

```ibl
[sense:startup]{query:"예비창업패키지", limit:10}
```

기본 출처는 창업진흥원 K-Startup이다. 사업의 공식 명칭이나 분야를 `query`에 넣는다. 여러 단어는 OR로 합치므로 모든 단어가 일치해야 하는 조건은 결과에서 확인한다. `limit`는 원하는 건수다.

중기부 자료까지 요청받으면 `source:"all"`로 양쪽을 시도할 수 있다. 합쳐진 `items`의 건수만 보지 말고 `kstartup`과 `mss` 각각의 결과를 확인한다. 중기부 연결은 폐기된 엔드포인트에 대해 `available:false`를 반환한 기록이 있다(2026-06, `tool_mss_biz.py`). 이 경우 해당 기관의 공고 원문에서 확인하고, 확인하지 못한 범위는 보고에 표시한다.

## 후보를 비교할 때

- `items`에서 사업명(`title`), 주관기관(`organizer`), 마감일(`deadline`), 상세 주소(`url`)를 읽는다. 날짜를 정규화한 행에는 `end_date`가 있으므로 그 값을 기준으로 마감 순서를 정할 수 있다.
- 예비·초기·도약 단계는 후보를 찾는 검색어다. 실제 업력, 대상, 접수 마감 시각과 지원 규모는 공고 원문 또는 첨부에서 확인한다.
- 결과가 비면 검색어를 넓히기 전에 출처 오류와 정상 빈 목록을 구별한다. 등록된 반복 조회가 필요할 때는 [trigger.md](trigger.md)를 연다.

호출 인자와 반환 필드는 `data/packages/installed/tools/startup/ibl_actions.yaml`과 같은 폴더의 `handler.py`에서 확인한다.
