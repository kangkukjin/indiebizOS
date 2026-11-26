# 부동산 시세·매물 가이드

`[sense:realty]` 단일 액션. **`source`로 데이터 종류를 가른다:**
- `source:"molit"` (기본) — 국토부 공개 실거래가(체결된 과거 거래 = **시세**). **type × deal 매트릭스**가 핵심 분기. 링크·사진 없음.
- `source:"zigbang"` — 직방 **현재 매물**(지금 나온 호가·사진·클릭 링크). 빌라/원룸/오피스텔. ↓ "source=zigbang" 절.
- `source:"naver"` — 네이버부동산 **현재 매물**(아파트·단지 강함, 단지명 직조회). ↓ "source=naver" 절.

> 희소 매물은 포털 광고가 있어도 조건을 충족하는 후보가 부족하면 중개사 블로그·지역 카페까지 검색한다. 기존 `[sense:search]`·`[sense:crawl]`을 쓰며, 순서와 검증은 `real_estate.md` §6 참조.

---

## source=molit — 핵심 분기: type × deal

```
[sense:realty]{region_code:"11680", type:"apt", deal:"trade"}
```

| | `deal:"trade"` (매매) | `deal:"rent"` (전월세) |
|---|---|---|
| `type:"apt"` (아파트) | 아파트 매매 실거래 | 아파트 전월세 |
| `type:"house"` (단독/다가구) | 단독·다가구 매매 | 단독·다가구 전월세 |
| `type:"villa"` (연립/다세대) | 연립·다세대 매매 | 연립·다세대 전월세 |

기본값: `type:"apt"`, `deal:"trade"`. 즉 파라미터 생략하면 **아파트 매매** 조회. `region` 이름(예 "강남구")만 줘도 코드 자동 해소.

---

## source=zigbang — 현재 매물(호가·링크)

```
[sense:realty]{source:"zigbang", region:"평택 죽백동", type:"villa", deal:"rent", lease:"전세"}
```
- `region`(동·지명·건물명) 또는 `lat`/`lng`. `type`=villa/oneroom/officetel. `deal`=trade/rent + `lease`=전세|월세(좁힘).
- `deposit_max`·`rent_max`(만원), `radius`(m, 기본 3000), `limit`(1~50, 기본 30). 네이버의 최대 60을 직방에 적용하지 않는다.
- `area_m2`는 전용면적만(없으면 null), 공급/계약면적은 별도 칸이다. 반경 전체의 격자를 조회하고 상세 ID를 중복 제거한다. 일부 실패의 `PARTIAL_SOURCE`는 `$error.partial`에서 성공 매물과 오류를 함께 보존한다(상세: real_estate.md).
- 반환 records `{title, meta, summary, url, image}` — url=직방 매물 페이지, image=썸네일.
- **아파트·단독/다가구는 직방 약함** → `source:"naver"` 또는 real_estate.md §5·§6(당근·현지 부동산).

---

## source=naver — 네이버부동산 현재 매물(아파트·단지 검색)

```
[sense:realty]{source:"naver", region:"평택 비전동", type:"apt", lease:"전세", deposit_max:25000}
[sense:realty]{source:"naver", region:"우미린센트럴파크", deal:"trade"}   # 아파트 단지명 직조회
```
- `region`=동 이름 **또는 아파트 단지명**(동 우선, 없으면 단지). `type`=apt(기본)/officetel/villa/house(단독다가구)/oneroom.
- `deal`/`lease`는 zigbang과 동일. `deposit_min`/`deposit_max`(만원, 서버필터), `rent_max`(만원), `limit`(기본 30, 최대 60).
- 반환 items `{title, meta, summary, url, image}` — url=네이버 매물 페이지(m.land), 동일매물 자동 묶음.
- 주소가 모호하면 상위 행정구역을 포함한 지역명으로 조회한다. 출처의 오류와 정상 빈 결과를 구분한다.

---

## 국토부 실거래가 조회 인자

| 키 | 필수 | 설명 |
|---|---|---|
| `region_code` | 지역 이름 또는 코드 | 시군구 코드 5자리. 이름으로 해소되지 않으면 `op:"codes"`에서 대상 지역을 확인 |
| `type` | (기본 apt) | `apt` \| `house` \| `villa` |
| `deal` | (기본 trade) | `trade` \| `rent` |
| `start_month` | (생략 시 이번 달보다 두 달 전) | `YYYYMM` 형식 (예: `202604`) |
| `end_month` | (생략 시 이번 달) | `YYYYMM` 형식. 범위 조회 |
| `count_per_month` | (생략=전부) | 월별 반환 건수 상한. 생략하면 그 달 거래 전부(페이징). 잘리면 봉투 `truncated:true`·`total` 로 신고. **`source=molit` 전용** — zigbang·naver 는 이 키를 무시하고 응답에 `무시된_파라미터` 로 신고한다(호가 소스의 상한은 `limit`) |

### region_code 조회

지역 코드를 모르면 먼저 별도 도구로 조회:
```
[sense:realty]{op:"codes", city:"서울"}     # 보조: 법정동 코드 목록
```
동명이면 상위 행정구역을 대조해 시군구를 정한다.

---

기간 기본값과 가격 단위의 구현은 `data/packages/installed/tools/real-estate/handler.py`에서 확인한다. 국토부 거래 원장의 금액은 만원 단위이고 공통 숫자 필드 `price`는 원 단위다.

## 표준 워크플로우

### 1) 강남 아파트 최근 매매
```
[sense:realty]{region_code:"11680"}
→ 기본값으로 apt+trade, 이번 달을 포함한 최근 3개월
```

### 2) 강남 아파트 1년 전월세 조회
```
[sense:realty]{region_code:"11680", deal:"rent",
               start_month:"202505", end_month:"202604"}
```

### 3) 단독·다가구 매매 동향 (구별 비교)
```
[sense:realty]{region_code:"11680", type:"house", deal:"trade"}
[sense:realty]{region_code:"11200", type:"house", deal:"trade"}
[sense:realty]{region_code:"11500", type:"house", deal:"trade"}
→ 결과 비교
```

### 4) 월별 풍부한 표본 (검색 건수 늘리기)
```
[sense:realty]{region_code:"11680", count_per_month:100,
               start_month:"202601", end_month:"202604"}
```

### 5) 시각화로 연결
```
[sense:realty]{region_code:"11680", start_month:"202505", end_month:"202604"}
  >> [table:chart]{chart_type:"line", x:"조회년월", y:"price"}
```

---

## 자주 하는 실수

- 시군구 이름으로 조회가 비면 `op:"codes"`에서 현행 5자리 코드를 확인한다.
- **start_month 형식**: `2026-04`나 `2026/04` 안 됨. 반드시 `202604`.
- **type/deal 잘못 조합**: 둘 다 enum이라 오타나면 에러. `type:"apartment"`(X), `deal:"sale"`(X).
- **`truncated:true` 무시**: `count_per_month` 를 줬는데 `total` 이 더 크면 표본이 잘린 것 — 판정 전에 상한을 풀어라.
- **외국 부동산**: 이 액션은 한국만. 국토부 API 한계.

## 관련

- 현재 매물(호가·사진·링크) — `[sense:realty]{source:"naver"}`(아파트·단지) / `[sense:realty]{source:"zigbang"}`(빌라/원룸/오피스텔). 매물 검색 전반은 `real_estate.md`.
- 상권 분석 — `[sense:commercial]`로 지명·좌표 주변의 상가를 조회한다.
