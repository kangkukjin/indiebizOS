# 중고 매물 검색 가이드 — [sense:used]{source}

> 2026-07-12 결정화·실측 기준. 자주 하는 중고물건 검색을 즉석 코드(ddg `site:` 해킹) 대신
> 단일 어휘로. 소스마다 액션이 아니라 **한 액션 + source 파라미터**(직방 `sense:realty{source}` 선례).

## 1. 기본 사용법

```
[sense:used]{source: "bunjang", query: "맥미니 m4 pro"}
[sense:used]{source: "danggeun", query: "아이폰 15", region: "죽백동"}
[sense:used]{source: "joongna", query: "소니 카메라"}
[sense:used]{source: "naver", query: "닌텐도 스위치"}
```

- **query**(필수) 검색어 · **limit** 개수(기본 15) · **region** 지역 필터(source별 의미 다름 — §3) · **sold** true=판매완료 매물만(bunjang 전용 — §2-2)
- 통화 = `items[{title, meta, summary, url, image, price, …}]` → `>>` 조합 가능. 수치·지역·상태는 구조 칸(price·location/region·sold·updated_at)으로 읽는다
- 글마다 `listing_id`(`장터:글번호`)·`status`·`currency`가 온다. 네이버 카페 글에는 번호를 주지 않고, 중고나라는 상태를 읽지 못한다. 같은 결과의 `.매물`은 번호가 있는 글만 명사의 행으로 준다
- 시세나 되팔 값을 견줄 때는 명사로 읽는다. `[noun:매물]{검색어, 장터, 지역}`=올라온 글, `[noun:판매]{검색어}`=팔린 것으로 표시된 글과 값(표시가), `[noun:동급]{기준}`=팔린 값을 되팔 값으로 써도 될 만큼 같은 물건. 칸과 쓰는 법은 `describe:["noun:동급"]`
- 개수에서 끊겼으면 `truncated:true`다. 중고나라는 검색 첫 화면(50건)까지만 읽는다
- `scope: workspace` — 순수 검색이라 project_id 불요

## 2. 소스 선택 기준

| source | 코퍼스 | 강점 | region 의미 |
|--------|--------|------|------------|
| **bunjang**(기본) | 번개장터 전국 | 웹 검색 API의 매물 JSON, 광고·추천 제외; 위치는 미제공 가능 | 위치 substring **후필터 표본**(예 "청주") — §2-1 |
| **danggeun** | 당근 직거래 | 전국 최신 목록 + 인근 동 표시(`nearby`, 2026-11 변경), 설명·사진·매물 동 | 동 이름(예 "죽백동", **필수**) → 지역ID 자동 해소 |
| **joongna** | 중고나라 web | 전국, RSC 파싱(best-effort — 일부 필드 누락 가능) | 미지원 |
| **naver** | 네이버 카페(중고나라 등) | 게시글 단위, API 키 기반 | 미지원 |

**판단 규칙:**
- "우리 동네 / 근처 / 직거래" → **danggeun + region(동 이름)** 후 `nearby==true` 행을 고른다 — 웹 검색 자체는 전국이다(§3).
- 전국 매물 → **bunjang**. 현재 응답에 위치가 없을 수 있으므로 지역 검색은 **danggeun**을 우선한다.
- 망라 검색 → 병렬 조합: `[sense:used]{source:"danggeun",…} & [sense:used]{source:"bunjang",…}`

### 2-1. 번개장터 검색과 region 표본 (2026-11-10 확인)

`GET /api/search/v8/web/search`에 `policyKey=pw.product.keyword`, `q`, `sort=latest`를 전달한다.
`mainGrid.searchResponse.data`의 실제 매물만 추출하고 외부·유료 광고와 추천 목록은 제외한다.
다음 페이지는 응답의 불투명 `cursor`를 그대로 전달한다. `size=40`보다 많이 반환할 수 있어
실제 매물 수로 **최대 5쪽·200매물**을 제한한다. 구조 미발견·HTTP 오류는 0건 성공이 아니며,
뒤쪽 실패는 앞서 얻은 매물과 원천 절단 사유를 보존한다.

지역 이름을 API 필터로 보내지 않는다. region 을 주면 위치 칸에 그 문자열이 든 매물만 남긴다.
현재 검색 응답에서 위치가 빠질 수 있으며, 이때는 `location:null`이고 지역 판정에서 제외한다.
봉투가 해석을 말한다 — `scanned`(훑은 행)·`unlocated`(위치 미표기로 뺀 행)·상한에 닿아 limit 을 못 채우면
`truncations:[{scope:"source", reason:"scan_limit"}]`. 그래서 0건은 "그 지역 매물 없음"이 아니라
"최신 200행 표본에 없음"이다 — 동네 매물 질문은 danggeun 으로 가라.

### 2-2. 판매완료 매물만 — `sold:true` (2026-11-29 실측)

판매 중인 글의 값은 팔리지 않고 남은 글의 값이다. 실제로 팔린 값과 팔린 때를 읽으려면 판매완료 매물을 본다.
번개장터만 지원한다. 아래는 고쳐 쓰는 출발점이다.

```
[sense:used]{source: "bunjang", query: "<품목>", sold: true, limit: <개수>}
```

- **원천 계약**: 인자 없이 물으면 판매중만 온다. `status=SOLD_OUT` 은 판매중에 판매완료를 **더해** 준다(판매완료만이
  아니다). 그래서 도구가 최대 5쪽·200매물을 훑어 판매완료 행만 남긴다. `scanned` 가 훑은 수다. limit 을 못 채우면
  `truncations scan_limit` 이 붙는다 — 0건은 "팔린 것 없음"이 아니라 "최신 표본에 없음"이다. `total_estimate` 는
  싣지 않는다(원천의 합계가 판매중+판매완료라서).
- **값의 뜻**: `price` 는 판매자가 마지막에 적은 표시가다. 흥정 뒤의 실제 결제액과 다를 수 있다. `updated_at` 은 글이
  마지막으로 바뀐 시각으로, 팔린 때의 근사다. 한 달에 몇 건 팔렸는지는 이 칸으로 센다. 판매완료로 바꾸지 않은
  거래는 보이지 않으므로 건수는 하한이다.
- **넓은 검색어는 상한에 걸린다**: 매물이 아주 많은 검색어(실측: "닌텐도 스위치")는 최신 200건 안에 판매완료가 몇 건 안 든다.
  그러면 결과가 '불완전'으로 돌아오고 모은 행은 부분 결과에 실린다. 품목·판본까지 좁혀 묻는다(실측: "게임보이 어드밴스 SP" 는
  49건을 훑어 10건).
- **섞임**: 검색어에 다른 판본·부속품·개조품이 섞여 온다. 값의 분포를 내기 전에 제목으로 같은 물건인지 가른다.
- **다른 원천**: danggeun·joongna·naver 에 `sold:true` 를 주면 `unsupported_option` 으로 거절한다. 당근 검색은 어떤
  인자로도 판매중 글만 준다(실측). 당근 글의 거래완료 여부는 개별 글 주소를 열어야 보인다.

## 3. 당근(danggeun) 내부 동작과 함정 — 2026-07-12 실측

핸들러(`shopping-assistant/tool_used.py` `search_danggeun`)는 2단으로 동작한다:

1. **지역 해소**: `GET www.daangn.com/kr/api/v1/regions/keyword?keyword={region}` → `locations[0].id`
   (시도·시군구·동 depth까지 반환. 키·쿠키 불요, 브라우저 UA만)
2. **검색**(2026-11-28 재실측으로 교체): 옛 로더 `_data=routes/kr.search.buy-sell._index` 는 라우트 이름이
   `routes/_buy-sell-shell.kr.search.buy-sell._index` 로 바뀌어 **HTTP 403**(`x-remix-error`)이 된다 — 11-25~28
   보고서의 "당근 403" 이 이것이며 차단이 아니다(새 이름의 `_data=` 도 singleFetch 판이라 400). 이제
   `GET …/kr/search/buy-sell/?in=x-{id}&q={query}` 는 `search_region` 쿠키(30분)를 심고 `in` 을 뺀 주소로 301 한다.
   핸들러는 **쿠키를 지니는 세션으로 리다이렉트를 따라가** SSR HTML 의 `window.__remixContext` →
   `state.loaderData` 에서 `buySellArticles` 를 가진 칸을 읽는다(라우트 이름 무관). 쿠키 없이 따라가면 접속 IP 동네가 쓰인다.
   → `buySellArticles[{title, content, price, thumbnail, status, createdAt, region{name}, href}]` + `nearbyRegions`
   (한 응답에 수백 건). 행의 `region` 이 **매물의 실제 동**이고 `search_region` 이 검색 동네다.

**함정(코드가 이미 처리하지만, 직접 만질 때 주의):**
- ★`in=` 슬러그의 한글 이름은 **장식이고 숫자 ID만 유효** — 이름이 틀려도 에러 없이 ID의
  지역이 조용히 나온다(예: `죽백동-1372`는 의정부 녹양동). 반드시 regions/keyword로 해소.
- ★당근 HTML 응답에 charset 헤더가 없어 requests가 ISO-8859-1로 디코딩=한글 모지바케 →
  `_get`이 UTF-8 강제 보정.
- ★구조를 못 찾으면(로더 JSON 에 buySellArticles 없음) `error_type:"source_changed"` 실패다 — 0건이 아니다.
- ★같은 요청이 한 번은 283건, 몇 분 뒤 0건(광고도 0, 응답 지연 3초대)을 준 실측이 있다 — 당근 검색 서버가
  느리면 빈 목록으로 떨어진다. 핸들러는 0건이면 한 번 다시 묻고, 그래도 0건이면 성공 0건에 `empty_notes`
  (미확인)를 싣는다. 이 0건으로 "매물 없음"을 단정하지 말 것.
- ★결과 스코프 = **전국**(2026-11-28 실측: 가경동·역삼동이 같은 271건·같은 순서). 동네는 결과를 거르지 않는다.
  봉투의 `scope:"nationwide"`, 행의 `nearby`(매물 동이 검색 동네의 인근 동 목록 `nearby_regions` 에 듦 — 동 이름
  대조라 다른 시 동명이 섞일 수 있다), `nearby_total` 을 읽는다. 인근 매물은 앞에 온다. `nearby_total:0` 은 이
  전국 최신 표본에 인근 매물이 없다는 뜻이지 그 동네에 매물이 없다는 뜻이 아니다. GPS 반경 지정은 앱 전용.
- **region 필수** — 지역 없는 요청은 당근이 접속 IP 로 동네를 추정해 조용히 스코프한다(실측). 고르지 않은
  동네의 결과를 전체처럼 줄 수 없어 거절한다.
- 필터 파라미터는 `in`·`category_id`뿐 — 가격 조건은 items 후필터로.

## 4. 옛 실패 지식 (재-즉석코딩 방지)

- **ddg `site:bunjang.co.kr OR site:daangn.com` 해킹은 은퇴** — 이 액션이 대체. 검색엔진 경유는
  낡은 캐시·매물 아닌 페이지가 섞인다.
- 번개장터/중고나라의 **Playwright SPA 셀렉터는 빈 껍데기**(클라이언트 렌더) — 내부 API/RSC로 대체됨.
- 당근은 2026-07 SSR JSON-LD 경로가 2026-09 에 사라졌다 — 페이지 구조는 또 바뀐다. 구조 미발견은
  `source_changed` 로 드러나고, 주간 정직성 스윕이 `shape_variants` 의 source=danggeun 줄을 돌려 0행을 경보(불변식 G)한다.
  위 §3 레시피가 정본.

## 5. 부동산과의 경계

당근 **부동산**(realty.daangn.com)은 다른 코퍼스·다른 함정(동 필터 미적용 SSR)이다 —
부동산 매물은 `[sense:realty]{source: molit/zigbang}` + `real_estate.md` 가이드를 따를 것.
중고 물건 검색만 이 액션이다.
