# 신문 제작 가이드

신문 앱에서 ‘새 신문 발행’을 누르면 허브가 저장된 제호와 키워드로 종합판을 만듭니다. 폰·원격 버튼은 등록 스크립트 `신문발행`을 백그라운드로 시작하고 즉시 작업 접수증을 받습니다. ‘발행 상태’에서 진행·완료·오류를 확인합니다. 데스크톱 계기는 종합판과 Hacker News 판의 기존 편집·발행 경로를 사용합니다. 가족 사진으로 만드는 신문은 [가족신문 가이드](family_news.md)를 따릅니다.

## 발행 모델 — '판(edition)'

신문은 **열 때마다 재취재하지 않습니다.** '새로 발행'을 누를 때만 뉴스를 긁어 **판**을 만들고, 다음에 열면 저장된 판을 그대로 보여줍니다. 판은 앱모드 프로젝트 `outputs/` 아래 **최신 하나**만 유지(덮어쓰기)하며, 같은 `sections`에서 **세 파일**을 파생합니다:

| 파일 | 용도 | 누가 읽나 |
|------|------|-----------|
| `outputs/newspaper_current.json` | 구조화 판(sections 원본) | **데스크탑 계기가 카드 그리드로 재렌더** (`loadEdition`) |
| `outputs/newspaper_current.md` | 사람이 읽는 마크다운 | 폰/원격 뷰어(@hub), 파일 공유 |
| `outputs/newspaper_current.html` | 자기완결 HTML(제호·마스트헤드) | 폰 '저장·공유'(카톡 등) |

★ 셋 다 `project_id: "앱모드"` 로 저장. 데스크톱 계기는 JSON을, 폰 뷰어는 마크다운을 읽습니다.

JSON 판 구조(`loadEdition`이 기대하는 형태):
```json
{ "title": "청주 데일리", "keywords": ["AI", "청주", ...],
  "sections": [ { "keyword": "🔥 오늘의 핫토픽", "items": [ {"title":..., "url":..., "summary":..., "role":"hot"} ] }, ... ],
  "dateLabel": "2026년 7월 11일 (토)", "issuedAt": "2026-07-11T..." }
```

## 종합판 발행

1. 허브가 앱모드 프로젝트의 `outputs/newspaper_config.json`에서 제호와 키워드를 읽습니다.
2. `sense:search`의 Google News 배치 검색으로 키워드와 핫토픽을 한 번에 취재합니다. 키워드마다 편집장이 최대 7건을 고릅니다.
3. 핫토픽을 먼저 싣고 설정한 키워드 순서로 섹션을 조립합니다. 같은 판에서 JSON·마크다운·HTML을 만들고 날짜별 JSON을 `outputs/newspaper_archive/`에 남깁니다.

`curate`는 넓게 오버페치(~100 후보) 후 경량 AI '편집장'이 dedup + 뉴스가치 순 상위 N(=curate 값)을 뽑고, 각 기사에 role을 붙입니다:
- `hot` — 여러 매체가 널리 다룸
- `delta` — 사용자 관점 코어(`vault/위키/관점 코어.md`) 대비 새 정보. **관점 코어가 없으면 조용히 뉴스가치 휴리스틱으로 폴백**(개인화 미반영일 수 있음).
- `surface` — 지배 프레임과 결이 다른 이질 1건(필터버블 반대힘).

뽑히지 않은 나머지는 응답의 `pool` 필드로 반환되어, 편집신문(사용자 큐레이션)에서 대체 후보로 쓰입니다. 응답의 `perspective` 필드(true/false)가 관점 코어 반영 여부이며, 판 JSON에도 저장되어 데스크탑 상단바에 "💡 관점 반영/일반 판"으로 표시됩니다.

**소스**: 영어 키워드 섹션에는 **가디언(The Guardian)**이 자동 합류합니다 — `sources` 파라미터(기본 `"gnews,guardian"`, `"gnews"`로 끔). 구현은 web 패키지 `[sense:search]{source: "guardian"}`(+`GUARDIAN_API_KEY`, 2026-08-05 어휘 압축으로 study 에서 흡수). 한국어 키워드는 가디언 코퍼스에 없어 자동 생략. 요청한 Guardian 합류가 인증·통신 오류로 실패하면 검색 응답의 `errors`에 남기고 확보한 Google News 행은 보존합니다. 이를 정상 무결과로 간주하지 않습니다.

## 핵심 원칙

1. **"신문 만들어"라고 하면 항상 같은 포맷** — 2컬럼 카드 그리드 + 기사 링크.
2. **섹션당 기사 수 기본 7개** (`curate: 7`, 계기의 `SECTION_SIZE = 7` 과 일치). 핫토픽·키워드 섹션 모두 7.
3. **브라우저 자동 열기 없음** — 판 파일에 저장하고, 계기/뷰어가 읽어 표시합니다. (옛 `>> [limbs:os_open]` 는 은퇴.)
## 공유

- **파일 공유**: 파생된 `newspaper_current.html` 을 카톡 등으로 첨부(폰 뷰어의 '저장·공유' 버튼). 또는 데스크탑 'HTML 내보내기'(Blob 다운로드).
- **링크 발행**: `[table:document]{format: "markdown", ...}` >> `[others:publish]{title: ..., slug: "newspaper-<YYYYMMDD>"}` → Nostr NIP-23 njump 링크. 같은 slug 재발행 = 같은 주소 갱신.
