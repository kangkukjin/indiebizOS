# 사업·아이템·이웃·메시지 관리

사업의 공개 범위를 정하고, 아이템을 진열하거나 이웃의 연락처와 대화 이력을 다룰 때 쓴다. 공동 주문·승인처럼 여러 사람이 상태를 바꾸는 업무는 [managed_records.md](managed_records.md)를 연다.

## 0. 아이템 = 공유창고 진열대 (2026-07-29)

비즈니스 **아이템은 곧 공유창고에 진열되는 물건**입니다. 아이템을 넣거나 고치면 다음이 자동으로 따라옵니다(사용자가 따로 "발행"하지 않습니다):

```
공유창고/<비즈니스 레벨>/<비즈니스 이름>/<제목>.md      ← 낱개 문서(이웃 폴러·AI 가 집어가는 알갱이)
공유창고/<비즈니스 레벨>/<비즈니스 이름>/<제목> 1.jpg    ← 사진 사본(공개면이 EXIF 벗겨 서빙)
공유창고/<비즈니스 레벨>/<비즈니스 이름> 카탈로그.html   ← 사람이 여는 표지 한 장(사진 축소판 임베드)
```

- 공개 범위 = **비즈니스의 레벨**(아이템별 레벨은 없습니다). 레벨을 바꾸면 진열 위치가 통째로 옮겨집니다.
- 화면에서는 비즈니스 계기의 **아이템** 탭에서 제목·설명·사진을 편집합니다. IBL에서 사진을 추가할 때는 아래 `add_image` 예시처럼 파일 경로를 넘깁니다.
- 물질화·청소는 `backend/datastore/warehouse_items.py`, 카탈로그 디자인은 `backend/datastore/warehouse_catalog.py`.
  기계가 만든 파일만 사이드카(`.gen_items.json`)로 추적해 지우므로 사용자가 손으로 넣은 파일은 절대 건드리지 않습니다.

```
[self:business]{store: "item"}                                          # 전체 아이템(비즈니스 무관, op:list 기본)
[self:business]{store: "item", search: "책상"}                           # 제목·설명 검색
[self:business]{store: "item", business_id: 6}                          # 한 비즈니스의 아이템만
[self:business]{store: "item", op: "save", business_id: 6, title: "원목 책상", description: "…"}
[self:business]{store: "item", op: "add_image", id: 9, path: "/…/photo.jpg"}
```

★파라미터 함정 둘: 아이템 본문은 `details` 가 아니라 **`description`** 이고(DB 컬럼명 `details` 와 다름),
`id` 는 **생성/수정을 가르는 스위치**입니다 — 새 아이템을 만들 때 `id` 를 넘기면 수정으로 오독됩니다.
(`item_id`·`business_id` 는 `id` 의 별칭이지만, `store:"item"` 의 `business_id` 는 *소속* 지정이라 별개 파라미터입니다.)

---

## 1. 도메인 개념

### 비즈니스(business) — "내가 이웃에게 제공하거나 요청하는 것의 종류"

초기 영역의 용도는 다음과 같습니다. 현재 이름과 공개 레벨은 `[self:business]{store:"business",op:"list"}`로 확인합니다.

| 이름 | 의미 |
|---|---|
| 나눕니다 | 기부·나눔 |
| 구합니다 | 구인·구직·구매 요청 |
| 놉시다 | 함께 할 일 (모임·활동) |
| 빌려줍니다 | 대여·렌탈 |
| 소개합니다 | 소개·추천 |
| 팔아요 | 판매 |
| 할수있습니다 | 서비스 제공 |

이건 거래 분류가 아니라 **관계 기반 교환의 명명법**입니다. 사용자가 자유롭게 추가·수정 가능.

### 이웃(neighbor) — 관계의 단위

`name`은 표시 이름이고, **실제 연락은 `contacts` 테이블의 contact_type + contact_value 쌍**으로 이루어집니다. 한 이웃은 여러 연락 수단을 가질 수 있음 (이메일 + Nostr 등).

### 레벨(level) 시스템 — 정보 공개 통제 ⭐

비즈니스 도메인의 핵심 의미는 **레벨 시스템**에 있습니다:

- 모든 비즈니스에 `level` (0~4) 부여
- 모든 이웃에 `info_level` (0~4) 부여
- **각 이웃에게는 그 이웃의 info_level 이하 비즈니스만 공개**
- `business_documents` 테이블이 레벨별로 자동 생성된 "공개 비즈니스 목록"을 보관

| level | 의미 (관례) |
|---|---|
| 0 | 가장 공개적 — 누구에게나 |
| 1~3 | 단계적 공개 |
| 4 | 가장 친밀한 관계에만 |

`info_share=0`인 이웃은 비공개 — 정보 공유 안 함.

---

## 이웃과 대화 찾기

```ibl
[others:neighbor]{op:"list", search:"통닭"}
```

조회한 ID로 `[others:neighbor]{op:"detail", neighbor_id:$이웃}`을 호출하면 연락처와 최근 메시지를 함께 볼 수 있다. 이웃을 새로 저장할 때는 `op:"save"`와 `name`을 주고, 연락처를 추가할 때는 `op:"contact_add"`에 `neighbor_id`, `contact_type`, `contact_value`를 준다. 동명이인이면 연락처로 먼저 구분한다.

연락이 뜸해진 사람을 찾을 때는 `[noun:소원해진이웃]{기준일:$오늘}`을 쓴다. 30일 넘게 주고받던 이웃 가운데 각자의 평소 간격의 세 배보다 오래 연락이 없는 사람이다. 전화·카카오톡은 기록에 없으므로 "연락이 끊겼다"고 단정하지 않는다.

대화 목록은 `[others:messages]{op:"inbox"}`, 한 이웃과의 대화는 `[others:messages]{op:"thread", neighbor_id:$이웃}`으로 읽는다.

## 이웃에게 발신할 때

```ibl
[others:channel_send]{channel_type:"email", to:"김이웃", subject:"주문 확인", body:"주문 내역을 확인해 주세요."}
```

수신자 이름 또는 주인 별칭을 주면 주소록에서 해소한다. 미등록 주소의 `needs_confirmation`이나 동명이인 후보가 돌아오면 대상부터 확인한다. Nostr 발신에는 시스템 신원이 필요하다.

발신 경로가 성공·실패 이력을 기록한다(`backend/ibl/channel_engine.py`의 `_channel_send`). 응답의 `message_id` 또는 `event_id`와 오류를 확인한다. 같은 발신을 수동으로 메시지 원장에 한 번 더 추가하면 중복될 수 있다.

## 문서와 지침 관리

`[self:business]{store:"document",op:"list"}`로 레벨별 공개 문서를 읽고, 사업·아이템에서 문서를 재생성할 때는 `op:"regenerate"`를 쓴다. 레벨별 근무지침을 수정할 때는 `store:"guideline",op:"save"`에 `level`과 바꿀 `title` 또는 `content`를 준다.

## 관리 화면이나 집계가 필요한 경우

운영 중인 REST 경로·입력은 `backend/surface/api_business.py`에서 확인한다. 조인이 필요한 집계에서는 `[sense:sqlite]{op:"schema",path:"~workspace/data/business.db",table:"neighbors"}`로 실제 스키마를 먼저 읽는다. 아이템 변경은 위의 사업 어휘로 처리해야 진열 파일도 함께 갱신된다. 이웃과의 약속을 등록하려면 [calendar.md](calendar.md)를 연다.
