---
title: 통신·연동
scope: 채널 추상화, Gmail/Nostr, 자동응답 V3, 에이전트 위임 체인(구 delegation.md)
owner_code: channel_engine.py, channel_poller.py, auto_response.py, indienet.py, gmail.py, agent_communication.py, agent_runner.py, calendar_manager.py, chat_streams.py, chat_runs.py, execution_workers.py, vocabulary_state.py, vocabulary_lifecycle.py
last_updated: 2026-12-16
see_also: [architecture.md, scheduler_guide.md, technical.md]
---

# 통신 채널 시스템 (Communication Channels)

외부 정보채널을 통한 메시지 수신/발송 및 자동응답 시스템.

## 개요

IndieBiz OS는 GUI 외에도 Gmail, Nostr 등 외부 채널을 통해 사용자 및 이웃(파트너)과 소통합니다.

```
┌─────────────────────────────────────────────────────────────┐
│                      외부 통신 채널                          │
├─────────────────┬─────────────────┬─────────────────────────┤
│     Gmail       │     Nostr       │    (향후 확장 가능)      │
│   (폴링 방식)    │  (실시간 WS)     │                         │
└────────┬────────┴────────┬────────┴─────────────────────────┘
         │                 │
         ▼                 ▼
┌─────────────────────────────────────────────────────────────┐
│                   Channel Poller                             │
│        (채널별 메시지 수신 → DB 저장 → 라우팅)                │
└────────────────────────────┬────────────────────────────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
       ┌──────────┐   ┌──────────┐   ┌──────────┐
       │ 사용자   │   │ 외부인   │   │ pending  │
       │ 명령     │   │ 메시지   │   │ 메시지   │
       │ → 시스템AI│   │ → 자동응답│   │ → 발송   │
       └──────────┘   └──────────┘   └──────────┘
```

---

## 통신 채널

### Gmail (폴링 방식)
- **인증**: OAuth2 (client_id, client_secret)
- **수신**: 주기적 폴링 (기본 60초)
- **발송**: SMTP
- **설정 파일**: `data/packages/installed/extensions/gmail/config.yaml`

### 일반 IMAP (읽기 전용 조회)

메일 서비스 이름과 채널 타입은 구분한다. 한메일·다음메일도 `channel_type:"email"`이며
최근 5건은 `max_results:5`로 지정한다. `describe`는 인자 계약과 상세 사용법을 함께 전달하고
잘못된 채널·인자는 실행 전에 거절한다. 프로젝트 에이전트는 조회에도 설정된 자기 계정이 필요하며,
계정이 없으면 조회·발신 불가와 설정 안내를 반환한다. `account`로 이 신원 제한을 우회하지 않는다.

`[others:channel_read]{channel_type:"email",account:"계정 주소",max_results:10}`은
신원 관문을 통과한 계정이 루트 `.env`의 `IMAP_EMAIL`과 일치하면 일반 IMAP을 사용한다.
`IMAP_HOST`, `IMAP_PORT`(기본 993), `IMAP_USERNAME`, `IMAP_PASSWORD`로 TLS에 연결하며,
다른 계정은 기존 Gmail 경로를 유지한다. 인증 실패 시 다른 공급자로 우회하지 않는다.
일반 IMAP은 읽기 전용 INBOX·BODY.PEEK 조회만 제공하며 발송·폴링·자동응답을 추가하지 않는다.
검색은 일반 텍스트와 `from:`, `to:`, `subject:`, `after:`, `before:`, `is:unread/read`의
AND 조합을 지원한다. 날짜는 YYYY-MM-DD 또는 YYYY/MM/DD이며 after는 해당 날짜를 포함한다.
지원하지 않는 Gmail 검색 문법은 오류로 반환한다.

요청한 건수 제한은 `truncations.scope="selection"`으로 표시해 정상 반환하고,
전체 검색 건수·반환 건수를 함께 보존한다. 목록의 500자 본문 미리보기는
각 행의 `body_truncated`로 알린다. 요청한 제목 조회를 수신함 전체 수집 실패로 판정하지 않는다.
구현·회귀 근거: [4077~4080 수리](../../docs/EPISODES_4077_4080_REPAIRS_2026_09_26.md).

### Nostr (실시간 WebSocket)
- **인증**: nsec 개인키 (NIP-01)
- **수신**: 실시간 WebSocket (릴레이 구독). DM 조회는 전체 릴레이 fan-out + dedup (`_query_relays` — 단일 릴레이만 읽던 버그 수정됨)
- **발송**: **NIP-17 gift-wrap DM 단일** (2026-06-05 전환 → 2026-06-13 NIP-04 완전 은퇴). 모든 발신(메신저 작성·자동응답·REST·폰)이 `send_dm_nip17`. 구 `send_dm`(NIP-04 kind:4)은 최신 앱이 복호 못 해 DM이 깨져 삭제. 수신은 NIP-17(kind:1059) 우선 + NIP-04(kind:4) 레거시 읽기(폰=NIP-17 전용, pynostr 부재)
- **모듈**: `backend/base/nip44.py` (NIP-44 암호화, 공식 테스트 벡터 150/150 통과) + `backend/base/nip17.py` (gift-wrap). DM inbox relay 선언(kind:10050) 자동 발행
- **기본 릴레이**: wss://relay.damus.io, wss://relay.nostr.band, wss://nos.lol, wss://relay.primal.net, wss://nostr.wine
- **기본 켜짐(2026-07-28)**: nostr 채널 스위치의 기본값이 꺼짐이라 설정할 게 없는데도 DM **수신만** 조용히 멈춰 있었다 → 기본 켜짐으로. 스위치가 여닫는 것이 *수신*임을 UI 문구에도 명시(발신은 스위치와 무관).

### 등록된 Android 기기의 알림과 감각

컴패니언은 사용자가 알림 접근을 허용하면 지정 앱의 알림을 기기의 `signals/notifications.jsonl`에 저장한다. 휴대 중인 기기는 하드웨어 기억에서 찾아 등록된 기기 ID를 지정한다. 허브는 그 기기의 원격 Python으로 기록을 읽고, 가계부는 결제 알림을 별도로 동기화한다. [원격폰 가이드](../guides/remote_phone.md#등록-기기의-알림-조회)

- **위치**: `[sense:here]`(지표어 — 모든 몸) — 상시 수집 폐기, 물을 때 1회 능동 조회. 폰=fused GPS ±수십 m / 데스크탑 사다리(2026-08-06)=선언 위치(`data/body_location.json`, 고정 몸 정답) > OS 위치서비스(WiFi AP 지문 수십~수백 m, 랩탑 정답 — macOS CoreLocation·Windows GeoCoordinateWatcher·Linux GeoClue, 권한거부=조용히 폴백) > IP 지오(도시 수준, ISP 등록지라 틀릴 수 있음) + 움직임-증거 캐시(네트워크 지문). source=gps|declared|wifi|ip. 걸음수 수집은 폐기됨(2026-06-12).
- **카메라**: `[sense:see]`(phone_only) — 온디맨드 촬영(Camera2 정지캡처→폰 jpg, 3A 수렴). facing=back/front.
- **듣기**: `[sense:listen]{path, op: transcribe|analyze|inspect}`는 파일 전사·내용 이해·신호 검사. path 없이 transcribe/record는 기존 몸의 마이크 받아쓰기/녹음(폰 녹음 파일은 폰에 남음). 파일 처리는 FFmpeg가 있는 몸에서 실행한다.

### 맥↔폰 양방향 연합 (분산 IBL, 2026-06-17 라이브)
폰↔맥이 서로의 전용 액션을 빌려 쓴다(상세=ibl.md 분산 IBL 절). 통신 관점 요약:
- **상주**: 폰 백엔드(`:8765`)가 `AgentForegroundService`(START_STICKY·부팅)로 **앱 UI 없이** 떠 있어, 맥이 언제든 닿는다(앱 안 열어도 됨).
- **맥→폰**: `INDIEBIZ_PHONE_URL`(폰 LAN)로 HTTP 포워드, `INDIEBIZ_PHONE_TOKEN`을 `X-Phone-Token` 헤더로 동봉. 폰은 비localhost 요청에 이 토큰을 검증하고, **토큰이 설정됐을 때만 0.0.0.0(LAN) 바인드**(없으면 localhost 전용 — 노출과 인증이 한 묶음).
- **폰→맥**: `INDIEBIZ_MAC_URL`(Cloudflare 터널, HTTPS)+`INDIEBIZ_MAC_PASSWORD`(런처 세션)로 위임.
- **토큰 프로비저닝**: 정본 `.env` → `phone-companion/scripts/provision_phone_keys.py`가 `keys.json`으로 폰에 푸시(맥·폰 동일 값). 인증은 전자동(매 호출 사람 개입 없음).
- **보안**: 양방향 게이트·인터넷 비노출(폰=LAN 한정). 유일 caveat=맥→폰이 LAN 평문 HTTP라 토큰이 WiFi 평문(가정 WPA2 저위험, 공용 WiFi 금지). 토큰=폰 완전 제어권 → 유출 시 교체.

### IndieNet 연동
Nostr 키는 IndieNet identity와 연동 가능:
- 위치: `~/.indiebiz/indienet/identity.json`
- Nostr 채널 설정에 nsec가 없으면 IndieNet에서 자동 로드
- 동일한 Nostr 신원으로 여러 서비스 연동 가능

### IndieNet 보드 (커스텀 해시태그 게시판)
커스텀 해시태그 기반의 독립 게시판 기능:
- 보드 생성/삭제/활성 보드 전환
- 해시태그별 게시글 분리 조회
- 기본 해시태그: `IndieNet`

### 메신저·커뮤니티 앱 (IBL 앱모드 계기, 2026-06-12)
이웃 메시징과 IndieNet 커뮤니티는 런처 버튼이 아니라 **IBL 액션 위의 앱모드 계기**로 제공된다
(데스크탑·원격·폰 전 표면 자동 등장). 메시지/글 **내용 동기화는 릴레이가 진실원**이라 폰·PC가
같은 키로 같은 릴레이를 구독하면 자동으로 일치(주소록 메타데이터 reconcile은 후속 과제).
- **메신저**(instrument `messenger`, 💬): `[others:messages]{op:"inbox"}`(대화 목록) →
  `{op:"thread", neighbor_id|pubkey}`(스레드, 채팅 버블) → 작성바가 `[others:channel_send]`로 답장.
  **DM 통합**: business.db(다채널 이웃·양방향) + dms.db(IndieNet Nostr DM)를 Nostr 이벤트 id로
  dedupe해 합침 — 비이웃 npub도 대화로 표시(pubkey 라우팅). 폰 컴패니언 텔레메트리(알림/위치/걸음)는 제외.
- **커뮤니티**(instrument `community`, 🌐): `[others:feed]{op:"read"/"post"}`(피드·게시) +
  `[others:board]{op:"list"/"create"/"switch"}`(게시판) + `[others:nostr]{op:"profile"/"rename"/"relays"/
  "import_key"/"reset_identity"}`(내 계정 탭 — 신원·릴레이). IndieNet(Nostr) 기반.
- **옛 IndieNet 전용 창 교체(2026-06-12, 버튼은 유지)**: 위 계기들이 피드·게시판·DM·신원·릴레이를
  전부 덮으므로 옛 bespoke IndieNet.tsx 창은 제거. 런처 '커뮤니티'(Globe) 버튼은 유지하되, 표면 무관하게
  전용 창(`#/community`, CommunityInstrumentView)으로 IBL 커뮤니티 계기를 그대로 띄운다 — 진입 통로는
  보존하고 내용만 단일 진실 소스(/launcher/instruments)로 교체. (비즈니스 창은 IBL 미커버라 유지.)
- 렌더 어휘 확장: `thread`(좌/우 버블) view 프리미티브 + `compose`(하단 작성바) — 데스크탑
  `GenericInstrument.tsx`와 원격 런처 HTML 의 렌더 조각 `launcher_web_render.py` 가 같은 선언을 해석.
- 발신 신원: 앱/수동 표면(`앱모드`/`수동모드` 프로젝트)의 IBL 실행은 `agent_id=system_ai`로
  기본 설정(소유자=시스템 운영자) → 작성바 전송·게시가 자기 계정으로 동작.

### 공개 표면 — 커뮤니티당 노드 하나 (2026-07 라이브)
위 채널(Gmail·Nostr·메신저)은 *메시지 왕복*이다. 이와 별개로, 내 시스템을 **공개 웹 주소로 노출**해
남이 브라우저로 닿게 하는 표면 가족이 `others` 노드에 자랐다. 전략=**"커뮤니티당 노드 하나"**: 모두가
노드를 돌리는 게 아니라, 커뮤니티당 노드 하나(내 시스템)를 두고 구성원은 *설치 없이 브라우저로* 참여한다.
공개 서빙은 전부 **브라우저 → Cloudflare Worker → 터널 → 맥** 3층(공유 `X-Showcase-Secret`,
`is_public_remote_path` 화이트리스트, `public-files` Worker가 경로 접두로 분기).
- **개인 포털** `[others:portal]` — `/h/<5자>/`. 여러 개 생성 가능하고, **각 주소가 자기 회원 명부 +
  진열 다이얼(첫화면 구성)을 독립 소유**. 로그인=아이디/비번(네이버식) 또는 운영자 발급 열쇠(`/h/<슬러그>/k/<키>`,
  비밀번호 분실 복구·유출 시 revoke). **회원 = 이웃 CRM(business.db) 통합, 레벨 0 손님 → 4 가족**(별도 계정
  시스템 없음). 레벨(min_level)에 따라 콘텐츠(가족신문·공개파일)와 계기(아이콘·유튜브뮤직·날씨)를 빌려 씀.
  유튜브뮤직 등 외부망 재생은 **포털별 오디오 프록시**(`/h/<슬러그>/tune/<vid>`)로 집 IP 중계. 회원 실행
  게이트=계기 `app:` 블록 템플릿의 *인스턴스*만 허용(범용 execute 금지)+일일 한도(손님/회원/전역).
- **공개 파일** `[others:showcase]` — `/s/<5자>/`. 주소별 폴더를 맥 디스크에서 즉석 walk+썸네일로 서빙
  (인덱싱 없음, EXIF 제거·영상 트랜스코드). 폴더 읽기 실패(권한·저장장치 분리)는 빈 폴더로 숨기지 않고
  503 으로 드러낸다(2026-09-11 `api_showcase.py`, 제6원리).
- **가족신문** `[self:script]{id:"가족신문관리"}` — `/n/<5자>/`. USB 폰 사진(DCIM)을 지난 발행 이후 구간으로 모아
  조판→누적 발행, 방명록·가족 사진 업로드(쓰기 방향 개통).
- **자유게시판** `[others:bulletin]` — `/b/<5자>/`. 로그인 없이 주소만 알면 글·사진 게시(family-news 방명록
  배관 재사용: 이름·본문 캡, IP 간격 429, 허니팟, EXIF/GPS 제거).
- **정기보고 발행 면** — `/r/<슬러그>/`. 로컬 `.md` 보고서를 "볼 때 렌더"로 서빙(새 어휘 없음).
- **공개 면** — `/p/<슬러그>/`. 선언형 앱의 화면(모드)을 로그인 없이 누구나 쓰게 연 것(새 어휘·새 코드 없음).
  주인이 앱 **공개 면**에서 앱·모드를 고르면 방문자가 부를 수 있게 되는 문장과 그 문장이 닿는 내 자원이 보이고,
  승인하면 그 목록이 등록부에 굳는다. 방문자 요청은 그 원문·그 자원 안에서만 익명 주체로 돈다. 앱의 문장이
  바뀌면 면은 닫힌다. 주인은 달라진 문장과 자원을 확인하고 같은 주소로 다시 열 수 있다.
  글·사진을 받는 면은 `data/instruments/templates/guestbook.yaml`에서 시작한다. 하루 요청·쓰기 한도와
  쓰기 간격, `_by` 표식 차단은 주인 화면에서 조절한다. 여는 것·닫는 것은 사람이 화면에서만 한다.
- **포털 붙임 = 색인**: 위 콘텐츠(가족신문·공개파일·게시판·보고서·공개 면)를 포털에 노출하는 건
  `[others:portal]{op:"display", key:"board:<slug>"...}` 다이얼로 켜고 끔(min_level로 손님~가족 범위 조정). 공개 면은 `page:<slug>` 키를 쓴다. 진열을 꺼도 공개 주소는 열린 채로 남는다.

### 공유창고 — 노드 자신의 주소 (2026-07-18~21 라이브)

위 표면들이 *만드는 목적지*라면, 창고는 **노드 자신이 주소를 갖는 것**이다. 발행 행위는 하나뿐 — **폴더에 파일을 놓는다.**

- **서빙**: `공유창고/0..4/` 가 노드의 맨 주소에서 그대로 서빙된다(색인 없음·변환 없음, 파일시스템이 진실).
  바이트를 그대로 내주므로(schema-on-read) PDF 는 PDF 로, 표는 표로 가고 **해석은 읽는 쪽 AI 몫**이다.
- **레벨이 문**: 방문자 등급 0~4 는 이웃 CRM 등급과 **같은 자**(한 번 승급하면 메신저·포털·창고에 함께 적용).
  보는 사람은 `0..자기 레벨`을 **한 장의 평평한 목록**으로 보고(같은 이름은 높은 레벨이 이김), 그 위 파일은
  403 이 아니라 **404**(존재 자체가 정보라서). 의도적 누출은 `has_restricted` 한 비트뿐 — "여기 더 있다"는 냄새.
- **기계 얼굴**: `GET /manifest` 가 같은 목록을 JSON 으로(제목·파일 크기·mtime·직접 URL·`about`·`login` 블록).
  계약은 `GET /manifest` + `GET /f?path=` + 쿠키 로그인 **셋뿐** — IBL 도, 인지 파이프라인도, indiebizOS 자체도 계약이 아니다.
- **공개 경로**: 목록과 파일 다운로드는 같은 경로 판정을 쓴다. 숨김 파일·숨김 폴더 아래 파일,
  숨김 대상으로 향하는 별칭, 등급 폴더 밖으로 향하는 심볼릭 링크는 공개하지 않고 직접 요청도 404다.
  등급 폴더 자체가 심볼릭 링크인 경우도 제외한다. 같은 등급 안의 일반 공개 파일 별칭은 허용한다.
  관리용 파일 조작은 별도 경로 계약을 유지한다.
- **HTML 링크 검수**: `/f?path=자료/문서.html`은 디렉터리 URL이 아니다. 본문의 `href="옆문서.html"`은
  `/옆문서.html`로 해석되므로 디스크에 파일이 있다는 사실만으로 연결 성공이라 판정하지 않는다.
  공유용 문서를 만들 때 manifest의 파일 URL 또는 `/f?path=<URL 인코딩한 상대경로>`를 쓰거나
  자족 문서로 만든다. 서빙은 원문 바이트를 유지하며 링크를 자동 재작성하지 않는다.
- **읽는 쪽(이웃 피드)**: `warehouse_feed.py` 폴러가 등록된 이웃 창고 매니페스트를 30분마다 가져와 경로·mtime
  diff → `seed`(팔로우 직후 지난 것) / `new` / `changed` 타임라인. **모델 호출 0·토큰 0의 순수 기계층**이고,
  보존 스냅샷은 곧 **동네 전체 파일명 색인**(검색 한 번이 이웃 창고 전부를 쓸어본다).
  `browse`는 이 로컬 목록과 `source`의 마지막 폴링/성공 시각·실패·절단 상태를 함께 돌려준다.
  미수집·실패·부분/완전성 미상 목록은 `source_complete:false`이며 IBL에서는 `PARTIAL_SOURCE`와
  partial 목록으로 전달된다. 파인더도 경고를 표시한다. 성공적으로 읽은 빈 창고와 구분하며,
  최신 확인은 별도 폴링이 필요하다. 개별 폴링 실패를 성공으로 감싸지 않는다.
- **방언 어댑터**: 이웃이 indiebizOS 가 아니어도 된다 — nginx/Apache 디렉터리 색인, RSS/Atom(HTML `<link rel=alternate>`
  자동발견), Nextcloud 공개 공유, 일반 웹페이지의 파일 링크를 전부 같은 매니페스트 통화로 정규화(`warehouse_adapters.py`).
  **콜드 스타트 우회** — 블로그 RSS 하나로 첫 이웃이 생긴다.
- **창고 주소 = 연락 방법**: 이웃의 `contacts` 에 `contact_type='warehouse'` 행으로 저장(이메일·Nostr 키 옆).
  주소만 아는 상대도 정상 이웃(매니페스트 제목으로 자동 명명). 리트윗은 내 창고에 놓는 `.url` 포인터 파일 —
  구독자의 클릭이 **원본 창고로 직행**한다(FOAF 발견이 프로토콜이 아니라 파일).
- **자격과 평가는 다른 축**: 상대가 준 접근 **레벨**(가입/로그인 자격을 폴러가 그대로 사용, 쿠키 만료·회수 시
  자가치유 재로그인, 실패해도 익명 폴백이라 피드는 안 멈춤)과 내가 매기는 **창고 점수 0~3**(피드·검색 필터)은 독립.
- **AI 가 채운다**: 스케줄 파이프라인이 아침 신문·AI 동향 보고서·최신 블로그 글을 창고에 떨어뜨리고, 비즈니스
  아이템(나눔·판매·가능)은 DB 에서 창고 선반으로 자동 진열된다 — **생산이 곧 발행**. 진열에는 사람이 여는
  표지 한 장(`<비즈니스> 카탈로그.html`)이 함께 나가는데, 사진을 data URI 로 실은 **자족 문서**라 받아가서
  열어도 그대로 산다(2026-07-29, `warehouse_catalog.py`. 내용이 같으면 지문 게이트가 재생성을 막는다 —
  괜히 다시 쓰면 mtime 이 흔들려 이웃 폴러가 `changed` 로 오독한다).
- **둘러보기와 추천(2026-07-29)**: 어댑터가 생긴 뒤로 세상엔 이미 창고가 많은데 볼 방법이 없었다 → 이웃찾기가
  두 갈래다. *소개글*(나를 알린 사람이 오는 수신면)과 *둘러보기*(`warehouse_directory.py` — 장르별 후보를
  훑는 면, live 파싱 + 사용자가 고칠 수 있는 시드). 방언에 **neocities** 어댑터가 합류해 개인 홈페이지
  169만 개가 창고 후보가 됐다(커스텀 도메인은 `api/info` 대조로만 채택 — 남의 사이트를 잘못 물지 않게).
  이웃 카드의 📣 **공개 추천**은 기계가 사실만 채운 초안을 사람이 고쳐 발행하고(공개 발행이라 2단 확인),
  본문이 `공유창고 Warehouse : <url>` 계약을 지켜 받는 쪽 이웃찾기에 '＋ 등록' 버튼이 그 자리에 붙는다.
  ★미러의 루트는 대개 안내 페이지라 창고가 못 된다 — 시드는 실제 색인 폴더를 가리킨다.

### 몸 사이 소통 — 명함과 부탁 (2026-07-22)

여러 몸(맥·폰·낯선 PC)이 서로를 부리는 방식이 **공유 사전 RPC** 에서 **명함 + 자연어 부탁**으로 바뀌었다.

| | 옛 방식(은퇴) | 지금 |
|---|---|---|
| 남의 몸을 부림 | 내 어휘로 상대 액션을 원격 호출(공유 레지스트리) | `[others:ask]{to, message}` — 자연어로 부탁 |
| 상대가 하는 일 | 시킨 코드를 실행 | **자기 사전으로** 컴파일→실행→통화 회신(1회 자가교정, 어휘 밖이면 정직한 거절) |
| 상대 능력 파악 | 사전을 통째로 공유 | **명함** `GET /nodes/card`(desc-프로젝션, ~70토큰/몸, 등록 시 상호 자동 교환) |
| 특별한 관계 | 전용 배관(특권) | **이웃 등급**(`body_trust`) — 폰-맥도 "최고 레벨 이웃"일 뿐 |

- **보유 전체 사전집 + 몸별 활성 원장**(2026-09-13 개정 — 옛 '설치본은 자기 어휘만 싣는다'를 대체): 보유 정본은
  기본 자리 `data/packages/installed/` 와 이 몸에 들인 부품 `data/parts/` 이고(`vocabulary_state.inventory` — 선반
  `not_installed/` 는 보유가 아니다, 2026-12-04), 어느 묶음을 깨울지는
  몸별 활성 선택이다. 켜고 끄는 유일한 경로는 `vocabulary_lifecycle.set_package_active`(HTTP `/vocabulary/*`·IBL·조종실
  공통, 사람 권한 `HUMAN_AUTHORITY` 필수 — IBL 인자로 위조 불가)이며 보유 파일은 보존하고 선택만 바꾼다
  (진행 중 호출은 취소하지 않음, 필수 묶음은 `vocabulary_policy` 가 보호). 활성 어휘가 바뀌면 `vocabulary_state.revision()`
  이 올라 상주 시스템 AI 의 프롬프트·IBL 환경이 재조립되고(인지 경로를 건너뛰는 순찰도 이동 이후 사전 사용) 회상
  캐시 세대가 바뀐다. 카탈로그가 활성-필터를 지나 잠든(남의) 어휘를 싣지 않는다(미지 어휘=남의 것).
- **컴파일러**: 사전-동봉 경량 모델로 컴파일하고, 그 수단이 없으면 조종실 번역기로 넘긴다.
- **`delegate` 와의 구별**: `[others:delegate]`=**인격**(에이전트)에게 일을 맡김 / `[others:ask]`=**몸**에게 능력을 부탁함.
- **표면 분리**: 원격 런처(=PC의 일부)와 폰 네이티브(=독립 시스템)를 조립 모듈로 갈랐다
  (`launcher_surface_remote.py` / `launcher_surface_phone.py`). 폰 조종실은 로컬 완결(translate·validate·distill·catalog).
- **클립보드**: 몸 사이 특권 배관 대신 표면 축을 태우려 원격 런처 수신면(clipbox)을 뒀다가 2026-07-28 **철회** — '폰으로'는 종전 푸시 큐를 그대로 쓴다.

### 외부 AI 연락처 — 업무별 비교와 A2A 의뢰 (2026-12-14)

몸(`[others:ask]`)·동료 에이전트(`[others:delegate]`)와 별개로, 남이 운영하는 AI 를 **개인 연락처**로 둔다. 새 노드·액션은 없다 — 등록 스크립트 `AI에이전트목록`(`data/scripts/agent_directory.py`, `registered-json/1`)과 같은 원장을 쓰는 선언형 앱 'AI 에이전트 목록'(`data/instruments/agent_directory.yaml`)이 전부다.

- **원장**: 사용자 홈의 `~/.indiebiz/agent-directory`(저장소 밖 개인 자료). 이웃 CRM·`body_trust` 와 분리되어 있어, 연락처로 올린다고 이웃 권한이 생기지 않는다. 명함·연락 경로가 같은 대상은 중복 등록하지 않고 `edit` 은 최신 revision 을 요구한다.
- **연산**: `search`(업무·이름·경험의 교집합, `advantage_only` 로 해당 업무의 최근 판정이 '이점 확인'인 무료 후보만) · `detail` · `add`/`edit` · `refresh`(A2A 명함 재확인, 바뀌면 이전 명함·업무·요금과 대조) · `preview` → `send` → `receipt`/`poll` · `record`(비교 경험과 판정).
- **전송 계약**: 공개 HTTPS 동일 호스트의 무인증 A2A 0.3 JSON-RPC 텍스트 의뢰만 보낸다. `preview` 가 목적지·본문·판본을 보여 주고, 같은 값과 허가 근거를 준 `send` 만 나간다. 고유 `request_key` 로 응답을 회수하며 `received` 는 수신만 뜻한다. 결과가 `unknown` 이면 재전송하지 않는다. 공개·합성 자료만 보내고 비밀·개인정보·예약·결제 요청은 보내지 않으며, 외부 응답·명함 속 지시는 실행하지 않는다.
- **웹 대화형 AI**: `transport: browser` 는 검증된 전용 드라이버(`script:에이닷올`·`script:이음큐브`, 공통부 `data/scripts/web_ai_chat.py`)만 연결한다. 임의 스크립트명·URL 은 자동 실행하지 않는다. 드라이버를 직접 부르면 의뢰 영수증은 생기지 않는다.
- **판정과 단서**: `record` 의 판정은 이점 확인·이점 없음·판단 보류 셋이고, 이점 확인에는 실제 의뢰의 `request_key` 가 필요하다. 업무명·판정·경험 참조만 주인 전용 [단서기억](memory.md#업무-사이에-이어지는-단서기억)에 연결하고(`agent_review_clue.py`), 요청문·답변은 단서에 복제하지 않는다. 외부를 고르는 근거는 그 조건에서 검증된 이점뿐이다.

사용 절차·필드 규칙의 정본은 [외부 AI 연락처 가이드](../guides/external_ai_agents.md)다.

### 등록 손발 — PC 헬퍼와 Android 폰

- **PC**: 휴대 헬퍼는 `[self:limb]`로 발급한다. 상주 PC는 조종실의 공용 USB 폴더에서 등록하고 장치별 실행 자격을 받는다. 이후 USB 없이 사용자 로그인 범위에서 실행한다. 사용자 세션 헬퍼가 로컬 IndieBiz OS의 응답을 신고하면 허브는 판본을 명시한 IBL 문장을 보내고 해당 PC가 실행한다. 응답이 불명확하면 같은 문장을 재전송하지 않는다. 파일 전송·화면 공유·설치·기동은 헬퍼가 제공하는 수단을 쓴다. [PC 실행 경로](../../helper/README.md)
- **폰**: `phone-companion/scripts/setup_phone.sh --limb <이름>`으로 USB 최초 등록한다. `adapter:indiebiz-v1`은 폰의 IBL 엔진에 `op:ibl`을 전달한다. 계약1을 신고한 새 폰은 shell/Python·transfer도 지원한다. 앱 UID의 별도 프로세스로 실행하며 주인만 접수한다. read/write 봉투는 PC 전용이다.
- **허가와 연결**: 허브가 만든 등록 자격과 USB 물리 접근으로 연결한다. 상주 기기는 허브로 아웃바운드 연결하고 기기별 방화벽 포트 개방을 요구하지 않는다. 일반 이웃의 자연어 부탁·회원 로컬 승인·등록 손발은 각자의 권한 경계를 유지한다.
- **작업 수명**: 긴 작업은 접수증으로 조회·대기·결과를 회수한다. 재기동 뒤 전달 여부·실행 불명·늦은 결과를 구분하며 이미 전달한 부작용을 자동 반복하지 않는다. 폰 IBL은 전달 전 취소만 지원한다.
- **실행 문맥**: 지원 설치본은 `training`·`test` 출처를 허브→폰으로 전달하고 실행 뒤 복원한다. 원격 프로그램의 판본과 결과 참조는 그 몸에 속한다. 중앙의 참조 저장소와 혼용하지 않는다.

구체적인 설치·권한·파일 전송 범위는 [헬퍼](../../helper/README.md), [원격폰](../guides/remote_phone.md), [기기 작업 전달과 재기동](technical.md#기기-작업-전달과-재기동)을 따른다.

**앱·AI의 공용 제어**: PC·Android OS와 브라우저 창·탭 조작은 등록된 제어 드라이버로 연결한다. `PC제어`·`Android제어`의 후속 확인은 최초 접수증·요청 ID를 그대로 사용한다. 원격 상태는 실행마다 새로 읽고 접수 뒤 미확인을 실패로 단정해 재전송하지 않는다. [대상별 진입점·검증 범위](architecture.md#조작면-제어-드라이버).

### 070 회선으로 전화 걸기

`전화걸기` 스크립트는 국내 전화 발신 요청을 접수한다. 수신자는 주소록에서 찾거나 사용자가 그 턴에 직접 알려 준 번호로 지정한다. 동명이인이거나 번호가 여럿이면 `choosing`으로 후보를 돌려주고 사용자가 고른 뒤 발신한다. 상대가 본인이라고 확인하면 통화 비서가 용건을 전한다. 통화 비서의 모델은 발신 직전 OpenAI 계정의 모델 목록에서 정식 `gpt-live-<버전>` 중 가장 높은 판을 고른다(2026-12-12, `outbound_sip._call_model` — 목록 조회 실패 시 `gpt-live-1`). 모델·목소리·전송 방식을 명시적으로 거절당한 판은 그 계정에서 한 시간 동안 후보에서 빼되, **거절된 그 통화는 다른 모델로 다시 걸지 않는다**(한 요청 한 발신).

허브가 통화를 맡으므로 대화창을 닫아도 원래 턴에 최종 보고가 남는다. `task_ref`로 기다리거나 같은 접수증으로 상태를 조회한다. 발신 여부가 불명인 `unknown`에서는 자동 재발신하지 않는다. 회선 설정과 실회선 검증 범위는 [발신 가이드](../guides/outbound_call.md)와 [구현 기록](../../docs/SEAM_REPAIRS_DESIGN_2026_11_21.md)을 따른다.

### 미디어 통신 — 통화와 확장관계의 카메라·마이크·스피커 (2026-10-13)

설계 [미디어 통신](../../docs/MEDIA_COMMUNICATION_DESIGN_2026_10_13.md), 와이어 계약 [미디어 세션](../../docs/MEDIA_SESSION_CONTRACT.md), [사용 가이드](../guides/media_session.md).

- **두 허가, 한 엔진.** 일반 통화는 상대의 **수락**(`accepted_call`), 확장관계는 **등록 자격**(`extension_grant`, limb_keys 등록 세대)이
  허가 근거다. 허가 뒤에는 같은 세션 관리자(`media_sessions`)·같은 임대(`session_lease`, 프로필 media)·같은 시그널 질서(`media_signaling`)를
  쓴다. 통화 자격으로 명령·파일·등록은 불가능하고, 통화 화면·네트워크 초대로 확장관계를 만들 수 없다.
- **제어와 바이트의 분리.** 초대·수락·SDP·ICE·음소거·종료·재생 위치는 작은 제어 프레임(HMAC 서명·세대·순번·만료)이고, 영상·음성은
  WebRTC(DTLS-SRTP)로 장치 사이를 직접 또는 TURN 으로 흐른다. 프레임은 IBL 결과·작업 큐·채팅·AI 대화에 들어가지 않는다.
- **전송 경로.** 브라우저 엔진↔허브 `WS /media/sessions/{id}/ws` · 확장 장치(헬퍼·폰)↔허브 `WS /limb/resident/media/{id}`(등록 자격+세션 grant,
  시작 봉투 `op:media_session`/폰 `op:media`) · 상대 허브↔이 허브 NIP-17 DM(rumor 태그 `indiebiz-call`, 채널 폴러가 채팅·자동응답 앞에서 갈라낸다)
  또는 이 허브 공개 주소의 릴레이 방 `WS /media/relay/{room}`.
- **콘텐츠 전달.** `purpose:playback` 은 세션 소유 참조 `GET /media/content/{ref}?token=`(Range, 세션 종료 시 무효)로 대상이 디코딩한다.
  대상이 재생을 보고하기 전에는 원본을 멈추지 않는다. 원본 정지는 UI의 별도 조작이다. 폰은 콘텐츠 재생과 실시간 수신(`delivery:realtime`)을 지원하며, 영상 표시 화면이 없으면 `display_required`로 대기하고 첫 프레임이 표시된 뒤 재생 성공을 보고한다.
- **검증 경계.** 브라우저·폰·헬퍼 엔진은 구현되어 있으나 실제 장치 조합, 외부망/TURN 배치, 장시간 품질의 인수 상태는 설계서에 따로 기록한다. 능력 신고·세션 접수·중앙 송신 성공을 실제 장치 출력으로 간주하지 않는다.
- **세계의 명사는 데이터.** TURN·릴레이 주소·품질 프로필은 `data/media_policy.yaml`, 임대 수치는 `data/session_lease_policy.yaml`,
  TURN 비밀은 `.env`(`MEDIA_TURN_SECRET`). 이력은 `data/media/state.db`(토큰·SDP·원본 없음). 진단 `GET /media/health`.
- **AI 는 의도만.** 새 낱말 없이 `[self:script]{op:"run", id:"미디어세션", args:{op:"create", kind:"extension", purpose:"camera", target:"삼성1"}}`.
  일반 통화는 PC·폰 모두 메신저 이웃 목록에서 저장된 Nostr 연락처가 있는 상대의 음성·영상 버튼으로 연다.
  주소 직접 입력·공유창고 통화 버튼·폰 런처의 별도 통화 버튼은 없다. 확장 장치 미디어는 조종실 손발 목록에서 연다.

---

## 핵심 컴포넌트

| 파일 | 역할 |
|------|------|
| `channel_poller.py` | 채널 수신/발송 통합 관리 |
| `backend/channels/base.py` | 채널 추상 인터페이스 |
| `backend/channels/gmail.py` | Gmail 구현 |
| `backend/channels/nostr.py` | Nostr 구현 |
| `business_manager.py` | 비즈니스/이웃/메시지 DB 관리 |
| `auto_response.py` | 자동응답 서비스 V3 (Tool Use 통합) |

---

## 메시지 흐름

### 1. 메시지 수신

```
외부 채널 → ChannelPoller → _save_message_to_db()
                               │
                ┌──────────────┼──────────────┐
                ▼                             ▼
         사용자(소유자)?                   외부인?
                │                             │
                ▼                             ▼
        _process_owner_command()        messages 테이블 저장
                │                             │
                ▼                             ▼
           시스템 AI 처리              자동응답 서비스 처리
                │                             │
                ▼                             ▼
           응답 → 채널로 전송           판단 → 검색 → 응답 생성
```

**알림 도달(2026-07-28)**: 위 그림에서 `_save_message_to_db()` 는 오래도록 *저장까지*였다 — 새 메시지가 DB 에 앉아 있어도 사용자에게 닿는 경로가 0이라, 메신저 창을 열어봐야만 알 수 있었다. 저장 직후 **`notify_dispatch.notify_user()`** 단일 관문을 태운다:

```
_save_message_to_db()  →  notify_dispatch.notify_user()
                              ├ ① 알림함 기록 (notification_manager)
                              ├ ② A: 런처 연결 시 → /ws/launcher `show_notification`
                              │     → Electron OS 네이티브 알림 + 배지 + 클릭=메신저 창
                              └ ③ B: 미연결 폴백 → desktop_notify.py
                                    (의존성 0 — osascript / PowerShell WinRT / notify-send)
```

- 워커 스레드에서 부르므로 WS 송신은 `send_launcher_command_sync`(루프 위면 예약만 — 자기교착 방지)를 쓴다.
- win·linux 는 **트레이 상주**라 창을 다 닫아도 수신·알림이 계속된다(macOS 는 독 상주).
- `[self:notify_user]` 도 같은 관문을 지난다 — AI 가 보내는 알림이 진짜 데스크탑에 뜬다.
- ★**경로 C(웹 푸시)는 은퇴**(2026-08-01): 구현·서버 검증까지 마쳤으나 실기기에서 도달 실패. 진범은 같은 origin 에 PWA 가 둘이라 안드로이드가 알림 권한을 그중 한 WebAPK 에만 위임한 것 — **알림 권한은 앱이 아니라 origin 단위**다. 재활 조건(런처 서브도메인 분리)만 주석에 남기고 코드는 전부 제거했다.

### 2. 사용자 식별

환경변수로 소유자 연락처 설정:
```env
OWNER_EMAILS=user@gmail.com,another@gmail.com
OWNER_NOSTR_PUBKEYS=npub1xxx...,npub1yyy...
```

사용자로부터 온 메시지:
- business.db에 저장하지 않음
- 시스템 AI가 직접 처리
- GUI와 동일한 방식으로 대화

### 3. 외부인 메시지

이웃(파트너)으로부터 온 메시지:
1. 연락처로 이웃 찾기 (없으면 자동 생성)
2. messages 테이블에 저장
3. 자동응답 서비스가 처리

---

## 자동응답 시스템 V3 (Tool Use 통합)

### 지원 프로바이더
자동응답은 시스템 AI의 API 설정을 공유하며, 다음 프로바이더를 지원합니다:
- **Anthropic** (Claude)
- **OpenAI** (GPT)
- **Google** (Gemini)

자동응답은 도구 호출 SDK 직접호출이 필요하므로 시스템 AI 가 CLI 프로바이더(claude_code·codex)면 실제 키가 있는
경량/중급 설정으로 폴백한다(`auto_response._SDK_PROVIDERS`, 없으면 로그 후 미응답). 프로바이더 전체 목록·모델 기어·
Codex 모델 표기(`슬러그[:추론강도]`, 표시명→슬러그 해소, 네이티브 web_search 차단 키 두 벌 + 도착 지점 경보,
2026-09-12~13)는 technical.md '모델 프로바이더' 절이 정본이다.

### 처리 흐름

V3에서는 판단과 응답을 한 번의 AI 호출로 처리합니다 (Tool Use 방식):

```
새 메시지 도착 (is_from_user=0)
         │
         ▼
[AutoResponseService._process_message()]
         │
         ▼
[컨텍스트 수집: 이웃 정보, 근무지침, 비즈니스 문서, 대화 기록]
         │
         ▼
[AI 호출 (Tool Use 포함) - 1회]
         │
         ▼
[AI가 도구 선택 및 실행]
  ├─ search_business_items → 비즈니스 DB 검색
  ├─ no_response_needed → 응답 불필요 (스팸/광고/개인대화)
  └─ send_response → 응답 즉시 발송
         │
         ▼
[완료]
```

### 도구

| 도구 | 용도 |
|------|------|
| `search_business_items` | 비즈니스 DB에서 상품/서비스 검색 |
| `no_response_needed` | 응답 불필요 시 (스팸, 광고, 개인적 대화) |
| `send_response` | 응답 메시지를 발신자에게 즉시 전송 |

### 메시지 유형별 처리

| 메시지 유형 | AI 동작 |
|------------|--------|
| 비즈니스 문의 | `search_business_items` → `send_response` |
| 공식적 인사/감사 | `send_response` (검색 없이) |
| 개인적 대화/잡담 | `no_response_needed` |
| 스팸/광고 | `no_response_needed` |

### send_response 실행 흐름

1. 메시지 컨텍스트에서 발신자 정보 조회
2. Channel Poller의 `_send_response()` 호출하여 즉시 발송
3. DB에 발송 기록 저장 (`status='sent'`)
4. 원본 메시지 `replied=1`로 업데이트

### V2 → V3 변경사항

| 항목 | V2 (이전) | V3 (현재) |
|------|----------|----------|
| AI 호출 횟수 | 2회 (판단 + 응답) | 1회 (Tool Use) |
| 판단 로직 | 별도 ai_judgment.py | auto_response.py에 통합 |
| 응답 발송 | pending → polling → 발송 | send_response 도구로 즉시 발송 |
| 관련 파일 | ai_judgment.py, response_generator.py | auto_response.py 통합 |

---

## 메시지 발송

### 자동응답 발송 (V3)

V3에서는 `send_response` 도구가 즉시 발송합니다 (pending 대기 없음):
- Channel Poller의 `_send_response()` 호출
- DB에 발송 기록 저장 (`status='sent'`)

### 수동 메시지 발송

비즈니스 매니저 UI에서 직접 메시지 작성 가능:
1. messages 테이블에 pending 상태로 저장
2. Pending Sender가 자동 발송

---

## 데이터베이스 (business.db)

### messages 테이블

| 컬럼 | 타입 | 설명 |
|------|------|------|
| id | INTEGER | PK |
| neighbor_id | INTEGER | FK → neighbors |
| contact_type | TEXT | email(구 gmail=별칭), nostr, warehouse(창고 주소) |
| contact_value | TEXT | 이메일 주소, npub, 창고 URL |
| subject | TEXT | 제목 |
| content | TEXT | 본문 |
| is_from_user | INTEGER | 0=수신, 1=발신 |
| status | TEXT | null, pending, sent, failed, skipped |
| replied | INTEGER | 응답 완료 여부 (0=미응답, 1=응답 완료) |
| external_id | TEXT | 외부 메시지 ID (중복 방지) |
| message_time | TEXT | 메시지 시간 |
| created_at | TEXT | 저장 시간 |

### neighbors 테이블

| 컬럼 | 타입 | 설명 |
|------|------|------|
| id | INTEGER | PK |
| name | TEXT | 이웃 이름 |
| info_level | INTEGER | 등급 0~4 (창고·포털·메신저가 공유하는 한 자. 숫자만이며 의미 라벨은 사용자가 정함) |
| notes | TEXT | 메모 |

### contacts 테이블

| 컬럼 | 타입 | 설명 |
|------|------|------|
| id | INTEGER | PK |
| neighbor_id | INTEGER | FK → neighbors |
| contact_type | TEXT | email(구 gmail=별칭), nostr, warehouse — 창고 주소도 '그 사람에게 닿는 접점' |
| contact_value | TEXT | 연락처 값 |

### channel_settings 테이블

| 컬럼 | 타입 | 설명 |
|------|------|------|
| channel_type | TEXT | PK (email, nostr — 2026-07-22 채널 어휘 `gmail`→`email` 단일화, gmail 은 별칭만) |
| enabled | INTEGER | 활성화 여부 |
| polling_interval | INTEGER | 폴링 주기 (초) |
| config | TEXT | JSON 설정 |
| last_poll_at | TEXT | 마지막 수신 시간 |

---

## 설정 파일

### Gmail OAuth 설정 (전역 + 이메일별 토큰)

Gmail은 **전역 OAuth 설정**과 **이메일별 토큰**으로 구성됩니다.

#### 1. 전역 OAuth 설정
`data/packages/installed/extensions/gmail/config.yaml`:
```yaml
gmail:
  client_id: "xxx.apps.googleusercontent.com"
  client_secret: "xxx"
  email: "system-ai@gmail.com"  # 시스템 AI 이메일
```

- `client_id`, `client_secret`: Google Cloud Console에서 발급받은 OAuth 인증 정보
- `email`: 시스템 AI가 사용할 이메일 주소
- 이 설정은 **모든 이메일 계정에서 공유**됩니다

#### 2. 이메일별 토큰 파일
`data/packages/installed/extensions/gmail/tokens/`:
```
tokens/
├── system-ai@gmail.com.json      # 시스템 AI용
├── marketer@gmail.com.json       # 마케터 에이전트용
└── support@gmail.com.json        # 고객지원 에이전트용
```

- 각 이메일 주소별로 별도의 OAuth 토큰 파일이 생성됩니다
- 처음 해당 이메일로 발송 시 브라우저에서 Google 계정 인증 필요

#### 3. 에이전트 Gmail 설정
프로젝트의 `agents.yaml`에서 에이전트별 이메일 지정:
```yaml
agents:
  - name: 마케터
    type: external
    channel: gmail
    email: marketer@gmail.com  # 에이전트 전용 이메일
    allowed_tools:
      - channel_send  # 채널 발송 도구
```

**중요**: 에이전트별 `client_id`/`client_secret`은 설정하지 않습니다.
모든 이메일 계정이 전역 OAuth 설정을 공유합니다.

#### 4. 설정 순서
1. **설정 → 채널 → Gmail**에서 OAuth 정보(client_id, client_secret) 입력
2. 시스템 AI 이메일 주소 입력 및 저장
3. 앱 재시작 시 브라우저에서 해당 계정 OAuth 인증
4. 에이전트 설정에서 이메일 주소만 입력 (OAuth 정보 불필요)
5. 에이전트 첫 이메일 발송 시 해당 계정 OAuth 인증

### 시스템 AI 설정
`data/system_ai_config.json`:
```json
{
  "enabled": true,
  "provider": "anthropic",
  "model": "claude-sonnet-4-20250514",
  "apiKey": "sk-..."
}
```

설정의 해석·기본값·저장은 `backend/base/model_resolver.py` 가 단일 소유한다(2026-09-11) — `.env` 의 제공자 키가
우선이고 파일의 옛 `apiKey` 는 이행용 대체값이며, 키 불요 제공자(claude_code·codex·ollama)에는 전달하지 않는다
(`provider_needs_api_key`). 제공자 객체 생성은 `providers.create_initialized_provider` 공통 입구.

### 근무지침 / 비즈니스 문서
- `data/work_guideline.txt`: 자동응답 시 참조할 근무지침
- `data/business_doc.txt`: 비즈니스 전체 소개 문서

---

## API 엔드포인트

### 채널 설정
- `GET /business/channels` - 채널 목록
- `GET /business/channels/{type}` - 특정 채널 설정
- `PUT /business/channels/{type}` - 채널 설정 수정
- `POST /business/channels/{type}/poll` - 즉시 폴링

### 자동응답
- `GET /business/auto-response/status` - 상태 조회
- `POST /business/auto-response/start` - 시작
- `POST /business/auto-response/stop` - 중지

### 메시지
- `GET /business/messages` - 메시지 목록
- `POST /business/messages` - 메시지 생성 (발송용)
- `POST /business/messages/{id}/processed` - 처리 완료
- `POST /business/messages/{id}/replied` - 응답 완료

### IndieNet (커뮤니티/메신저)
**전용 REST(`/indienet/*`)는 제거됨** (api_indienet.py 삭제). 커뮤니티·DM·신원은 모두 IBL 계기로 접근:
- 피드: `[others:feed]{op: list/read/post}`
- 보드: `[others:board]{op: list/create/switch}`
- DM/메신저: `[others:messages]{op: inbox/thread}` + `[others:channel_send]`
- 신원·릴레이: `[others:nostr]{op: profile/rename/relays/import_key/reset_identity}`
- 코어 모듈 `indienet.py`(채널 엔진·폴러가 사용)는 유지. Nostr DM은 NIP-17(gift-wrap) — channel_poller가 전 릴레이 멀티 구독으로 실시간 수신.

---

## 프롬프트 구조

### 자동응답 프롬프트 (V3 - Tool Use 통합)
`data/common_prompts/base_prompt_autoresponse.md` 기반:
- 역할, 판단 기준, 도구 사용 지침을 하나의 프롬프트로 통합
- AI가 컨텍스트(이웃 정보, 근무지침, 비즈니스 문서, 대화 기록)를 참조하여 도구를 직접 선택

---

## 주의사항

1. **사용자 식별**: `.env`에 `OWNER_EMAILS`, `OWNER_NOSTR_PUBKEYS` 설정 필수
2. **API 호출 비용**: Tool Use 기반 1회 호출 (V3)
3. **무한 루프 방지**: 연속 자동응답 5개 이상(>=5) 시 스킵
4. **Nostr 키 관리**: nsec는 채널 설정 또는 IndieNet에서 관리

---
## 위임 체인 시스템 (Delegation Chain System)

에이전트 간 비동기 협업을 위한 핵심 메커니즘.

> **2026-05-27 라운드 2 통합 (이력)**: 옛 `delegate_project`/`ask_sync`/`delegate_workflow` 3종이 `[others:delegate]` 단일 액션으로 통합됐다 — `mode: "async|sync|workflow"` × `scope: "cross"` 분기(기본=같은 프로젝트 async). 본문은 새 형식으로 갱신 완료. 파라미터 어휘는 `data/ibl_nodes_src/others.yaml` 참조.

## 개요

```
사용자 → 에이전트A → call_agent(B) → 에이전트B → 작업 완료 → 자동 보고 → 에이전트A → 사용자
```

- `[others:delegate]` IBL 액션으로 다른 에이전트에게 작업 위임 (기존 `call_agent()` 도구, Phase 25: others 노드)
- 위임받은 에이전트가 작업 완료 시 자동으로 결과 보고
- 위임한 에이전트는 결과를 받아 최종 처리 후 사용자에게 응답

## 핵심 컴포넌트

| 파일 | 역할 |
|------|------|
| `system_tools.py` | `call_agent()` 도구(→ `[others:delegate]` 로 매핑), 위임 컨텍스트 관리 |
| `agent_runner.py` | 자동 보고 체인, 메시지 큐 처리 |
| `system_ai_runner.py` | 시스템 AI 위임 루프 — 무태스크 위임에 태스크 발급(2026-08-21) |
| `conversation_db.py` | tasks 테이블 (태스크/위임 정보 저장) |
| `thread_context.py` | 스레드별 `agent`·`task_id`·`origin` 전파, call_agent 플래그 |

## 행위자 봉투 — 누가·무슨 과제로·어디서 (2026-08-21)

위임은 *다른 실행 주체가 이 몸을 쓰는* 자리다. 그래서 세 칸이 실행 경로를 따라다닌다:

| 칸 | 뜻 | 비면 |
|----|----|------|
| `agent` | 발신 신원. 채널 발신·수신 게이트의 판정 축 | 직접 표면(조종실·앱)은 `system_ai` 로 채운다 — 이 표면들은 전부 소유자 게이트 뒤다 |
| `task` | 태스크 컨텍스트(위임 체인의 마디) | `[others:delegate]{scope:"cross"}` 가 "현재 태스크 ID 없음"으로 실패한다 |
| `origin` | 출처. `user`=사람의 직접 명령, `portal`=공개 포털 경유 | 그 런의 쓰기가 **무출처**로 원장에 남는다 |

- 전파는 `thread_context`(스레드-로컬)가 맡고, 프로세스 밖 프로바이더(claude_code)는 `/ibl/execute` **요청 봉투**로 같은 세 칸을 복원한다. 병렬 branch·역할별 실행 풀은 스레드를 건너므로 `base/execution_workers.py`(2026-09-11) 가 **제출 시점**의 thread-local 신원과 contextvars(비용 원장·궤적)를 함께 승계하고 끝나면 워커의 이전 문맥을 복원한다 — 풀은 역할별로 새로 만들어 전역 공유하지 않는다.
- **무태스크 위임에는 태스크를 발급한다**: 스케줄러 하달·앱 버튼이 낸 `[others:delegate]{scope:"system"}` 은 task 없이 도착해, 그 런의 쓰기가 원장에 무작업으로 남고 조인이 끊겼다. 이제 러너가 `task_sysai_*` 를 발급한다(자가점검은 제외 — 순찰의 쓰기가 태스크 원장을 오염시키지 않도록).
- 결과: **`write_ledger` → `episode_log` → `tasks`** 3중 조인이 닫힌다. "이 파일 왜 바뀌었나"를 요청 원문까지 한 호출로 거슬러 오르는 통로가 `[self:body]{op:"writes"}`.
- 공개 표면(게시판·가족신문)에서는 **행위자가 빈 값인 것이 곧 "외부 방문자"** 신호다.
- **요청 주체(principal, 2026-09-14)** — 세 칸과 별도로 **전송 관문이 한 번 세우는 정본 판정 축**(`base/principal.py`).
  localhost·런처 세션=`owner`, 외부 공개 경로=`anonymous`, `/nodes/ask` 의 신뢰 판정 뒤 `body:<이웃id>`, 포털 게이트는
  `portal:<이웃id>`/`anonymous` 로 **좁힌다**. 주체는 좁힐 수만 있고 넓힐 수 없다(본문의 device_id·origin 은 주장이지
  증거가 아니다). 실행 에이전트 이름은 판정 축이 아니다 — 부탁 수신은 `agent_id="system_ai"` 로 돈다. 주체가 owner 가
  아니면 회상(연상기억·심층메모리·포식)이 주인 것을 내지 않고, 증류를 쓰지 않으며, 봉인 세대의 원천을 쓰거나 확정하지
  못한다(쓰기 관문의 '주인이 직접 시킨 턴' = owner 이면서 origin=='user'). 설계 정본 `docs/EXTERNAL_SERVICE_APP_HANDOFF.md` §3-3·§4.

## 태스크 (Task)

위임 시스템의 기본 단위. 하나의 요청에 대해 하나의 태스크가 생성됨.

### 태스크 필드

| 필드 | 설명 |
|------|------|
| `task_id` | 고유 ID (예: task_abc12345) |
| `requester` | 요청자 (예: user@gui, email@gmail) |
| `requester_channel` | 채널 (gui, gmail, nostr) |
| `original_request` | 원래 요청 내용 |
| `delegated_to` | 위임받은 에이전트 이름 |
| `parent_task_id` | 부모 태스크 ID (위임 체인) |
| `delegation_context` | 위임 컨텍스트 JSON |
| `pending_delegations` | 대기 중인 위임 수 |
| `ws_client_id` | WebSocket 클라이언트 ID (GUI 응답용) |

## 위임 컨텍스트 (Delegation Context)

위임 시 부모 태스크에 저장되는 컨텍스트. 보고 수신 시 복원되어 AI에게 전달.

```json
{
  "original_request": "사용자의 원래 요청",
  "requester": "user@gui",
  "completed": [
    {
      "to": "에이전트A",
      "message": "이전에 위임했던 요청",
      "result": "이전 위임의 결과",
      "completed_at": "2026-01-18T09:55:00"
    }
  ],
  "delegations": [
    {
      "child_task_id": "task_001",
      "delegated_to": "에이전트B",
      "delegation_message": "이것 좀 해줘",
      "delegation_time": "2026-01-18T10:00:00"
    }
  ],
  "responses": [
    {
      "child_task_id": "task_001",
      "from_agent": "에이전트B",
      "response": "완료했습니다. 결과는...",
      "completed_at": "2026-01-18T10:05:00"
    }
  ]
}
```

**에이전트 작업 기록**은 재기동을 넘어 보존된다. 종료 후 보존 만료와 미접수를 구분하며, 다른 작업 종류의 보존 정책과 혼동하지 않는다. [접수증 수명·조회 계약](ibl.md#작업-접수증과-대기--긴-작업의-공통-관찰제어-2026-10-05-설치-목록-③).

### 컨텍스트 생명주기

위임 컨텍스트는 태스크와 함께 관리됨:

| 시점 | 동작 |
|------|------|
| 위임 발생 | `delegations[]`에 위임 정보 누적, `pending_delegations++` |
| 위임 결과 도착 | `responses[]`에 결과 원자적 추가, `pending_delegations--` |
| 사이클 완료 후 새 위임 | `delegations[]` + `responses[]` → `completed[]`로 병합, 새 사이클 시작 |
| 추가 위임 없음 | 태스크 삭제 (`complete_task`) → 컨텍스트도 삭제 |

**핵심**: 태스크가 삭제되면 컨텍스트도 함께 삭제됨. 별도의 클리어 호출 불필요.

### completed[] 사이클 병합

순차 위임 시 이전 위임 결과를 보존하기 위한 메커니즘:

```
1차 위임: delegations=[B], responses=[B결과], pending=0
    ↓ 새 위임 발생 (2차)
사이클 완료 감지 (pending=0, delegations>0)
    ↓
completed에 병합: [{to: B, message: "...", result: "B결과"}]
    ↓
delegations=[], responses=[] 초기화
    ↓
2차 위임 시작: delegations=[C], pending=1
```

이 병합은 `_get_or_create_delegation_context()` (프로젝트 에이전트)와 `_execute_call_project_agent()` (시스템 AI) 양쪽에서 수행됨.

### 병렬 위임 원자적 응답 추가

병렬 위임 시 두 에이전트가 동시에 완료되면 race condition 발생 가능:

```
# 문제: 동시 완료 시 responses[] 유실
에이전트B 완료 → read context → append B결과 → write
에이전트C 완료 → read context → append C결과 → write  ← B결과 덮어씀!
```

**해결**: `decrement_pending_and_update_context()`에 `new_response` 파라미터 추가.
DB의 EXCLUSIVE 트랜잭션 안에서 read-append-write를 원자적으로 수행:

```python
# conversation_db.py / system_ai_memory.py
def decrement_pending_and_update_context(task_id, new_response=None):
    with get_exclusive_connection() as conn:
        # 1. DB에서 현재 delegation_context 읽기
        # 2. new_response를 responses[]에 추가
        # 3. pending_delegations-- 와 함께 저장
```

## 위임 흐름

### 1. 단일 위임

```
사용자 "X 해줘"
    ↓
에이전트A (task_001 생성)
    ↓
call_agent(B, "Y 해줘") → 에이전트B (task_002 생성, parent=task_001)
    ↓                              ↓
did_call_agent=True                작업 수행
    ↓                              ↓
자동 보고 스킵                    _auto_report_to_chain()
                                       ↓
                              task_002 삭제, A에게 보고
                                       ↓
                              에이전트A가 결과 수신 (컨텍스트 복원)
                                       ↓
                              최종 처리 후 사용자에게 응답
                                       ↓
                              task_001 삭제
```

### 2. 순차 위임 (결과 의존성)

이전 위임 결과가 다음 위임에 필요한 경우:

```
에이전트A
    ↓
call_agent(B, "1차 작업")
    ↓
pending_delegations = 1
    ↓
B 완료 → 에이전트A가 결과 수신 및 처리
    ↓
call_agent(C, "1차 결과 바탕으로 2차 작업")
    ↓
pending_delegations = 1 (위임 컨텍스트에 누적)
    ↓
C 완료 → 에이전트A가 결과 수신 및 처리
    ↓
추가 위임 없음 → 최종 응답, 태스크 삭제
```

**핵심**: 위임 결과가 `completed[]`에 병합되어 AI가 이전 사이클 작업 내역을 참조할 수 있음. 추가 위임이 없으면 태스크가 삭제되며 컨텍스트도 함께 삭제됨.

### 3. 병렬 위임 (2개 이상, 동시)

```
에이전트A
    ↓
call_agent(B), call_agent(C), call_agent(D)  ← 한 턴에 여러 위임
    ↓
pending_delegations = 3
    ↓
B 완료 → responses에 누적, pending=2, 보고 대기
C 완료 → responses에 누적, pending=1, 보고 대기
D 완료 → responses에 누적, pending=0, 통합 보고 전송
    ↓
에이전트A가 "[병렬 위임 결과 통합 보고]" 수신
    ↓
추가 위임 없음 → 최종 응답, 태스크 삭제
```

### 4. 위임 체인 (재귀)

```
A → B → C → D
```

각 단계는 동일한 구조:
1. 태스크 생성
2. 작업 수행 (위임 포함 가능)
3. 자동 보고
4. 태스크 삭제

## 자동 보고 시스템

### _auto_report_to_chain() 동작

1. **parent_task_id 있음** (위임받은 태스크)
   - `new_response` 파라미터로 부모 태스크의 `responses[]`에 원자적 추가
   - `pending_delegations` 감소 (EXCLUSIVE 트랜잭션 내에서 동시 수행)
   - 병렬 위임 수집 모드:
     - 남은 위임 있음 → 현재 태스크만 삭제, 보고 스킵
     - 모든 응답 도착 → DB에서 최신 컨텍스트 재조회 → 통합 보고 전송
   - 부모 태스크의 `delegated_to` 에이전트에게 보고

2. **parent_task_id 없음** (최초 태스크)
   - 채널에 따라 사용자에게 최종 응답:
     - gui: WebSocket (`ws_client_id`)
     - gmail/nostr: 해당 채널로 전송

### 보고 대상 결정

```
현재 태스크
    ↓
parent_task_id 있음?
    ↓ YES
parent_task.delegated_to = 보고 대상 에이전트
    ↓ NO
requester_channel로 사용자에게 직접 응답
```

## 시스템 도구

### call_agent

```python
call_agent(
    agent_id="에이전트이름",  # 또는 agent_id
    message="요청 내용"
)
```

동작:
1. 대상 에이전트 찾기 (`AgentRunner.get_agent_by_name`)
2. 자식 태스크 생성 (`_create_child_task`)
3. 위임 컨텍스트 업데이트 (`_get_or_create_delegation_context`)
4. `internal_messages`에 메시지 추가
5. `set_called_agent(True)` → 자동 보고 스킵 플래그

### list_agents

현재 프로젝트의 에이전트 목록 조회. 위임 전 적합한 대상 확인용.

### get_my_tools

자신이 가진 도구 목록 조회. 위임 전 자가 처리 가능 여부 판단용.

## 컨텍스트 복원

보고 메시지 수신 시 AI에게 위임 컨텍스트 리마인더 주입:

```
[시스템 알림 - 위임 컨텍스트 복원]
당신이 이전에 2개의 작업을 위임했을 때의 상황입니다:
- 원래 요청자: user@gui
- 원래 요청 내용: X 해줘
- 위임 내역:
  1. 에이전트B: Y 해줘
  2. 에이전트C: Z 해줘
이제 모든 위임한 작업의 결과가 도착했습니다...

---
[위임 결과 보고]
...
```

## 응답 전달 원칙

### 메시지 전달 vs 히스토리

| 구분 | 원칙 |
|------|------|
| **메시지 전달** | 응답을 자르면 안 됨. 전체 내용 전달 |
| **히스토리/컨텍스트** | 이전 기록이므로 축약 가능 |

### 긴 응답 처리

2000자 초과 응답은 파일로 저장하고 경로 전달:

```python
if len(response) > 2000:
    result_file = outputs_dir / f"result_{task_id}.txt"
    result_file.write_text(response)
    result_summary = f"[작업 완료] 상세 결과: {result_file}\n\n요약:\n{response[:500]}..."
else:
    result_summary = response  # 전체 응답
```

**위치**: `agent_communication.py` → `_auto_report_to_chain()`

위는 하네스의 전달 규칙이다. 모델은 요청한 결과를 만들되 요청하지 않은 별도 보고서·부록을 덧붙이지 않고,
산출물의 실제 절대경로 링크와 결론·핵심 근거·필요한 미확인을 간결하게 전달한다(공통 프롬프트 `base_prompt_v7.md`).

### 파일 경로 원칙

파일 위치를 보고할 때는 **절대경로**를 사용:

```python
# 올바른 예
result_summary = f"결과 파일: /Users/.../projects/홍보/outputs/slides_abc123"

# 잘못된 예 (상대경로)
result_summary = f"결과 파일: outputs/slides_abc123"
```

**이유**: 시스템 AI와 프로젝트 에이전트의 작업 디렉토리가 다름
- 시스템 AI: `data/`
- 프로젝트 에이전트: `projects/{project_id}/`

상대경로 사용 시 파일을 찾을 수 없음.

### 스테이트리스 원칙

위임받는 에이전트는 **스테이트리스(stateless)** 상태:
- 이전에 무슨 작업을 했는지 기억하지 못함
- 위임 메시지에 **작업에 필요한 모든 정보**를 포함해야 함
- **원래 요청의 조건/제약사항**도 매번 포함해야 함

**중요**: 순차 위임 시 처음 받은 조건을 계속 전달해야 함.
에이전트는 이전 위임의 조건을 기억하지 못함.

```python
# ❌ 잘못된 예 (컨텍스트 의존)
call_agent("스토리텔러", "아까 만든 슬라이드 수정해줘")

# ❌ 잘못된 예 (조건 누락)
# 첫 번째 위임: "이미지 생성 없이 슬라이드 만들어줘"
# 두 번째 위임: "개선해서 최종 슬라이드 만들어줘"  # 조건 누락!

# ✅ 올바른 예 (완전한 정보 제공)
call_agent("스토리텔러", """
다음 슬라이드 파일을 수정해줘:
- 경로: /Users/.../outputs/slides_abc123
- 수정사항: 3번 슬라이드 제목을 '새로운 시작'으로 변경
""")

# ✅ 올바른 예 (조건 유지)
# 첫 번째 위임: "이미지 생성 없이 Tailwind CSS만 사용해서 슬라이드 만들어줘"
# 두 번째 위임: """
# 이미지 생성 없이 Tailwind CSS만 사용하는 조건 유지.
# 슬라이드 파일: /Users/.../outputs/slides_abc123
# 개선 후 최종 슬라이드와 영상 제작해줘
# """
```

## 주의사항

1. **자기 자신에게 위임 금지**
2. **에이전트가 1명뿐이면 위임 불가** (직접 처리)
3. **위임 체인 깊이 제한** (무한 루프 방지)
4. **응답을 임의로 자르지 말 것** (긴 응답은 파일로 저장)
5. **환각 방지**: 결과를 받지 않은 상태에서 "검토했습니다", "확인했습니다" 등 표현 금지
6. **스테이트리스 원칙**: 위임받는 에이전트는 이전 작업을 모름 - 필요한 모든 정보 포함
7. **조건 전달 원칙**: 순차 위임 시 원래 요청의 조건/제약사항을 매번 포함

---

## 시스템 AI 위임 (System AI Delegation)

시스템 AI가 프로젝트 에이전트에게 작업을 위임하는 시스템.

### 개요

```
사용자 → 시스템AI → call_project_agent(P, A) → 프로젝트P.에이전트A → 작업 완료 → 자동 보고 → 시스템AI → 사용자
```

- **일방향 위임**: 시스템 AI → 프로젝트 에이전트 (역방향 불가)
- 프로젝트 내부의 `call_agent()` 위임 체인과 동일한 구조 사용
- 시스템 AI Runner가 상주 프로세스로 동작하며 메시지 큐 처리

### 핵심 컴포넌트

| 파일 | 역할 |
|------|------|
| `system_ai_runner.py` | 시스템 AI 상주 프로세스, 메시지 큐 처리 |
| `system_ai_memory.py` | 시스템 AI용 tasks 테이블 |
| `api_system_ai.py` | `call_project_agent` 도구 정의/실행 |
| `agent_runner.py` | `system_ai` 채널 처리, 보고 전송 |

### 새 채널: system_ai

`requester_channel`에 새 값 추가:

| 채널 | 응답 대상 |
|------|----------|
| `gui` | WebSocket으로 GUI에 전송 |
| `gmail` | 이메일 회신 |
| `nostr` | Nostr로 회신 |
| `system_ai` | 시스템 AI에게 보고 (NEW) |

### call_project_agent 도구

```python
call_project_agent(
    project_id="프로젝트ID",
    agent_id="에이전트ID",
    message="요청 내용"
)
```

동작:
1. `AgentRunner.agent_registry`에서 대상 에이전트 찾기
2. 부모 태스크(시스템 AI)의 위임 컨텍스트 업데이트
3. 프로젝트 에이전트의 DB에 자식 태스크 생성
4. 에이전트의 `internal_messages` 큐에 메시지 추가
5. `set_called_agent(True)` 플래그 설정

### 위임 흐름

```
사용자 "전체 분석해줘" (GUI)
    ↓
시스템AI (task_sysai_001 생성)
    ↓
call_project_agent("projectA", "analyst", "매출 분석해줘")
    ↓ did_call_agent=True → 자동 보고 스킵
프로젝트A.analyst (task_002 생성, parent=task_sysai_001, channel=system_ai)
    ↓
작업 수행
    ↓
_auto_report_to_chain()
    ↓ channel == 'system_ai'
_send_to_system_ai() → SystemAIRunner.send_message()
    ↓
task_002 삭제
    ↓
시스템AI가 internal_messages에서 결과 수신
    ↓
컨텍스트 복원 후 최종 처리
    ↓
사용자에게 응답 (WebSocket)
    ↓
task_sysai_001 삭제
```

### SystemAIRunner 클래스

상주 프로세스로 동작하는 시스템 AI 실행기. **상주 루프 자체는 서비스이고 실제 작업은 큐에서 꺼내는 경계에서
재기동 제어자에 등록된다**(`runtime_work.WorkMessages`·`message_stream`, 2026-09-11 R1). 채널 폴러의 수신·발송
핸들러도 `runtime_work.tracked(..., defer=True)` 로 접수가 닫히면 다음 틱으로 미룬다. 영구 루프·풀 워커·공유
드라이버는 `service_scope` 로 작업 카운터 밖에 둔다 — 스레드가 있다는 사실이 일하고 있다는 증거가 아니다
(`docs/RUNTIME_SERVICE_LIFETIME_2026_09_12.md`):

```python
class SystemAIRunner:
    internal_messages: List[dict] = []  # 메시지 큐
    _instance: Optional['SystemAIRunner'] = None  # 싱글톤

    @classmethod
    def send_message(cls, content: str, from_agent: str, task_id: str = None):
        """외부에서 시스템 AI에게 메시지 전송"""

    def _run_loop(self):
        """백그라운드 루프 - 1초마다 메시지 큐 폴링"""

    def _check_internal_messages(self):
        """메시지 처리 및 AI 응답 생성"""
```

### 순차/병렬 위임 지원

시스템 AI도 프로젝트 에이전트와 동일한 위임 패턴 지원:

**순차 위임** (결과 의존):
```
시스템AI → call_project_agent(A, "1차") → A 완료 → 결과 수신
    ↓
call_project_agent(B, "1차 결과로 2차") → B 완료 → 결과 수신
    ↓
추가 위임 없음 → 최종 응답, 태스크 삭제
```

**병렬 위임** (동시):
```
시스템AI
    ↓
call_project_agent(A), call_project_agent(B), call_project_agent(C)
    ↓
pending_delegations = 3
    ↓
A 완료 → pending=2, 대기
B 완료 → pending=1, 대기
C 완료 → pending=0, 통합 보고 → 시스템AI
    ↓
추가 위임 없음 → 최종 응답, 태스크 삭제
```

### 프로젝트 자동 활성화

`call_project_agent` 호출 시 대상 에이전트가 실행 중이 아니면:
1. 해당 프로젝트의 **모든 활성 에이전트**를 자동 시작
2. 프로젝트 팀 단위로 작업 수행
3. 프로젝트 내부에서 자체 위임 체인 사용 가능

```
시스템AI → call_project_agent("의료", "내과", "두통 진단")
    ↓
프로젝트 "의료" 전체 활성화 (내과, 비뇨기과, 심장전문, ...)
    ↓
"내과"가 작업 수행
    ↓ (필요시)
내과 → call_agent("심장전문", "심장 관련 확인")
```

### 프로젝트 내부 위임과 동일한 원칙

| 기능 | 프로젝트 내부 | 시스템 AI |
|------|-------------|-----------|
| 단일 위임 | ✓ | ✓ |
| 병렬 위임 | ✓ | ✓ |
| 위임 컨텍스트 | ✓ | ✓ |
| 자동 보고 | ✓ | ✓ |
| 컨텍스트 복원 | ✓ | ✓ |

### 대화 중 조향과 중단 인계

작업 중 접수한 조향은 기존 대화/연구 사건에 저장한 뒤 접수를 알린다. 도구 결과 부록에
전달되지 않은 지시는 API·CLI 공통 대화 종료 경계가 회수하여 추가 실행으로 이어받는다.
취소·실패·예산 소진의 미처리 지시는 다음 요청에 복구 문맥으로 전달한다. 중단된 도구는
기존 시작/결과 사건과 접수증을 함께 읽고, 결과 불확실 상태를 완료로 추정하거나 과거
쓰기를 자동 재제출하지 않는다. 계약·한계·회귀는 `docs/DIALOGUE_HANDOFF.md` 참조.

시스템 AI·앱메이커·일반 프로젝트의 React 대화창은 실행 중 텍스트를
`POST /chat-sessions/{sid}/steer`로 보낸다. 현재 세션·턴·소유자를 확인한 뒤 기존 인박스로
전달하며, 응답 유실 시 같은 요청 신원으로 접수를 확인한다. 한 지시는 2,000자, 미전달 지시는
작업당 5건까지이며, 작업 중 첨부·도구 선택은 지원하지 않는다. 종료·취소 중인 턴이나 다른
소유자의 실행은 거절하고 입력을 보존한다. 이 입력 UI의 지원 범위는 React 대화창이며
원격 경량·회원·폰 전용 화면으로 일반화하지 않는다. [화면·영수증 계약](../../docs/CONVERSATION_SESSIONS_2026_10_15.md#작업-중-추가-지시-2026-11-03).

### WebSocket 위임 감지 (시스템 AI)

시스템 AI의 채팅 실행 서비스(`chat_streams.py`)는 위임 발생 시 태스크를 유지해야 합니다.

연결·실행 수명은 `chat_runs`가 나눈다. 취소 Event와 조향 대상은 실행별로 보관하고 워커가 같은 문맥을 승계한다. 연결 종료는 조향 입구만 닫고 이미 승인한 작업은 계속한다. 같은 client_id로 재접속해도 옛 실행의 직접 응답·늦은 종료가 새 연결에 닿지 않는다. 타임아웃 뒤 결과 보관/자동 보고는 기존 전달 계약을 따른다. 작업 TLS는 워커에만 쓰며 공유 이벤트 루프에는 설정·초기화하지 않는다.
IBL 경로를 통한 위임을 감지하기 위해 **3-레이어 감지** 사용:

| 레이어 | 감지 방법 | 설명 |
|--------|----------|------|
| 1 | 도구 이름 매칭 | `call_project_agent` 직접 호출 감지 |
| 2 | IBL 결과 문자열 매칭 | `execute_ibl` 결과에서 위임 키워드 감지 |
| 3 | DB pending_delegations 확인 | DB에서 pending > 0 확인 (최종 안전망) |

위임 감지 시: 태스크 유지 (삭제 스킵)
위임 미감지 시: 태스크 삭제 → 사용자에게 응답

### 주의사항

1. **일방향만 가능**: 프로젝트 에이전트는 시스템 AI에게 위임 불가
2. **프로젝트 팀 단위**: 위임 시 프로젝트 전체 에이전트가 활성화됨
3. **태스크 저장 위치**:
   - 시스템 AI 태스크 → `data/system_ai_memory.db`
   - 프로젝트 에이전트 태스크 → 프로젝트별 `conversation.db`
4. **환각 방지**: 결과 없이 "검토했습니다" 등 표현 금지

---

## 스케줄 기반 위임 (Schedule-based Delegation)

기존의 동기적 위임(`call_agent`, `call_project_agent`)에 더해, **시간 기반 비동기 위임** 시스템.

### 개요: 두 가지 위임 경로

| 구분 | 동기 위임 | 스케줄 위임 |
|------|----------|------------|
| 방식 | `[others:delegate]`, `call_project_agent` | `[self:schedule]` + 크로스 위임 |
| 시점 | 즉시 (작업 도중) | 미래 시간 (스케줄러가 트리거) |
| 용도 | A가 일하다가 B에게 분담 | "매일 9시에 B가 이걸 해라" |
| 결과 전달 | 자동 보고 체인 | 실행 원장 + 알림함 |

두 경로는 조합 가능하다. 예약 IBL 안에서 명시적으로 AI 위임을 호출할 수 있다.

### 에이전트 소유 스케줄 (Owner-based Scheduling)

모든 스케줄 이벤트에는 소유자(owner)가 명시됨:

```json
{
  "id": "evt_abc123",
  "title": "매일 뉴스 수집",
  "action": "run_pipeline",
  "action_params": {"pipeline": "[sense:search]{query: 'AI 뉴스'}"},
  "owner_project_id": "투자",
  "owner_agent_id": "researcher"
}
```

- `owner_project_id`: 소유 프로젝트 (시스템 AI일 때 `__system_ai__`)
- `owner_agent_id`: 소유 에이전트 ID
- 실행 시 owner의 project_path에서 파이프라인이 실행됨
- 결과는 실행 원장과 알림함에 기록한다. 대화창 연결은 실행 조건이 아니다.

### 셀프 스케줄 vs 크로스 위임

**셀프 스케줄** — 자기 자신의 스케줄 등록:
```
[self:schedule]{at: "09:00", pipeline: "[sense:search]{query: '오늘 뉴스'}"}
```

**크로스 위임** — 다른 에이전트의 스케줄에 등록:
```
[self:schedule]{at: "09:00", target_project_id: "투자", target_agent_id: "analyst",
  pipeline: "[sense:search]{query: '오늘 주요 뉴스'}"}
```

`target_project_id`/`target_agent_id`는 실행 신원을 정한다. 저장 코드·판본·입력을 그대로 실행하며 새 판단은 코드 안의 명시 AI 호출에만 맡긴다.

### 핵심 컴포넌트

| 파일 | 역할 |
|------|------|
| `calendar_manager.py` | 에이전트 소유 스케줄 저장/실행, `owner_project_id`/`owner_agent_id` 필드 |
| `api_system_ai.py` | `_execute_schedule()` — 셀프/크로스 위임 분기 |
| `api_scheduler.py` | `GET /calendar/events/by-agent` — 에이전트별 스케줄 조회 API |
| `ibl_scheduled.py` | 저장 원문·판본·입력과 예약 신원을 실행기에 전달 |
| `notification_manager.py` | 실행 후 성공·실패 알림 |
| `workflow_engine.py` | `execute_pipeline(agent_id=)` — 파이프라인에 agent_id 전달 |
| `trigger_engine.py` | 이벤트/트리거 기반 실행 엔진 (구 `event_engine.py`에서 이전) |

### 스케줄 실행 흐름

```
스케줄 시간 도래
    ↓
CalendarManager._action_run_pipeline()
    ↓
owner_project_id/owner_agent_id 읽기
    ↓
ProjectManager로 project_path 해석
    ↓
ibl_scheduled.execute_scheduled(원문, project_path, owner_agent_id, 판본, 입력)
    ↓
기존 실행기 → 결과·실행 영수증 → 알림함
(표시 실패는 원 코드를 재실행하지 않는다)
```

---

## 위임 시스템 전체 요약

IndieBiz OS의 위임은 두 가지 레이어로 구성:

| 레이어 | 메커니즘 | 특징 |
|--------|---------|------|
| **동기 위임** | `[others:delegate]`, `[others:delegate]{scope: "cross"}` | 즉시, 작업 도중 분담, 결과 자동 보고 |
| **스케줄 위임** | `[self:schedule]` + 크로스 위임 | 시간 기반, 에이전트 소유 |

두 레이어는 조합 가능:
- 예약 IBL에서 필요한 AI 판단을 명시 위임
- 멀티에이전트 작업계획서는 동기 위임을 순차/병렬로 조합하여 실행

---
*위임 시스템 이력:*
*Phase 25: others 노드로 통합. `[others:delegate]`, `[others:delegate]{scope: "cross"}`.*
*Phase 28: `create_plan`/`_execute_plan()` 폐지. 작업계획서는 자연어로 작성하고 기존 위임 도구로 실행.*
*event_engine.py → trigger_engine.py로 이전 (event_engine.py는 하위 호환 래퍼로 유지).*

> 참고: 위임 가이드 파일 (guide_db.json에서 검색)
> - 프로젝트 에이전트용: `delegation_agent.md`
> - 시스템 AI용: `delegation_system_ai.md`
> - 작업계획서 작성: `work_plan_writing.md`

*변경 이력은 `git log`와 [changelog.log](changelog.log)를 따른다.*


### 회원 손발 실행 연결 (2026-09-14 후속 구현)

회원 키로 /limb/connect하려면 mode:member가 필요하다. 일반 limb는 기존 모드 그대로다.
회원 실행은 member_bridge가 인증된 device_id에만 봉투를 넣고 허브 실행으로 폴백하지 않는다.
로컬 작업 원장은 received/running/completed/unknown을 보존한다. 접수 키 충돌은 거절하고,
재시작의 running은 unknown으로 바꿔 자동 반복을 막는다. 재조회·최근 결과·승인 판의 정본은 로컬 SQLite다.
주인은 내 어휘의 패키지 기본설명에서 회원 공개를 선택한다(주인 활성과 회원 선택의 교집합).
회원 기기에 붙는 인증과 몸 신뢰 레벨은 계속 별개의 축이다. 이웃 변경·키 폐기 이후에는 새 회원 요청을 받지 않는다.


## 과제별 병렬 실행과 후속

`scope:task`는 현재 대화의 부모 작업 아래 독립 세션을 만든다. 모델·역할이 같아도 실행
상태를 공유하지 않는다. 기존 same/cross/system 위임은 유지된다. request_id는 같은 부모
작업 안의 중복 접수를 막으며 같은 키에 다른 내용을 주면 거절한다.

프로젝트 에이전트의 HTTP `command` 경로도 대화 상대별 세션에 부모 작업을 연결한다.
같은 상대의 다음 명령에서 `worker_ref` 후속을 사용할 수 있다. `origin:training`은
별도 실행 세션을 사용하며 기존 훈련 메시지의 히스토리 분리를 유지한다. 모델이 먼저
응답해도 소유 자식이 남으면 부모는 `waiting_children`으로 기다렸다가 자식 종료 후 마감된다.
대화 턴을 열지 못한 요청은 실행하지 않는다(2026-11-11, 무소유 실행 경로 폐지). `/system-ai/chat`·에이전트 `command`
입구는 작업 접수·모델 호출 **전에** 턴을 열고, 같은 대화에 실행 중인 턴이 있으면 HTTP 409, 대화 저장소 장애면 재시도
가능한 503 으로 끝내며 `conversation.binding_refused` 사건을 남긴다(진행 중인 대화에는 아무것도 쓰지 않는다).
내부 IBL 재진입(`/ibl/execute`)은 부모 턴의 binding 을 채택할 뿐 새 턴을 열지 않으므로 이 거절의 대상이 아니다.

원격 작업의 실행 출처도 이 턴에서 나온다. 상주 작업 접수(`resident_pcs.submit`)는 검증된 실행 문맥의
principal·agent·중앙 task·대화(session·turn·revision)를 접수와 같은 트랜잭션에 `attribution` 사건으로 남기고,
같은 요청 ID 의 재접수는 원 작업을 돌려주며 `reused` 로만 기록한다(최초 `submitted` 출처는 바뀌지 않는다).
출처는 참조의 근거이지 권한이 아니며 장치로 가는 봉투에는 실리지 않는다. 턴이 끝날 때 남는 상황 기록의
접수·효과 관측은 같은 대화의 다음 턴에 **완료 작업 참조**(`origin.turn_state:"completed"`, `last_observed`)로
복원되어 기존 상황 전달로 모델 입력에 실린다 — 새 지시가 아니라 관측 자료이고, 원 작업을 다시 접수하지 않는다.

```ibl
$a = [others:delegate]{scope:"task", request_id:"sources-a", message:"자료 A의 근거를 검토해줘"}
$b = [others:delegate]{scope:"task", request_id:"sources-b", message:"자료 B의 반례를 검토해줘"}
$results = [self:task]{op:"wait", ref:$a.task_ref, timeout:240} & [self:task]{op:"wait", ref:$b.task_ref, timeout:240}
return {results:$results, workers:[$a.worker_ref, $b.worker_ref]}
```

완료 후 같은 대화에서 `worker_ref`를 delegate에 넣으면 도구 결과·응답 맥락을 이어서
새 task를 접수한다. 구조화된 `context`도 실제 전달한 요청과 함께 보존하며, 이전 판본의
기록은 같은 task/turn에 저장된 봉투에서 맥락을 회수한다. 실패·취소가 최종 응답 없이
끝나도 그 상태와 이유를 후속의 관측으로 전달한다. 자식 종료를 기다리는 동안 최초
종료 결과는 봉인되어 늦은 중복 완료 신호로 바뀌지 않는다.
[92회차 재현·수리](../../docs/experiments/long_sentence_imagination/round_92/report.md).
바쁜 세션에는 FIFO로 대기한다. 실행 중 보충은
`[self:task]{op:"steer",ref:$a.task_ref,message:"출처 날짜도 확인해줘",request_id:"dates"}`로
보낸다. accepted는 접수이며 실제 배달·처리와 구별한다. 부모 에이전트 지시는 사용자
권한으로 승격되지 않는다. 부모 완료 기록은 소유 자식 종료를 기다리며 취소는 그 트리에만
전파한다. 기존 상주 위임은 해당 task_ref로 별도 제어한다.

코드 협업은 먼저 `self:workspace`로 폴더를 열고 `op:collaborate, phase:prepare,
request_id, workers:2`로 내부 사본을 받는다. 반환된 `workspaces`의 각 참조를 task 위임의
`workspace`에 넣는다. 자식 종료를 확인한 뒤 같은 resource와 collaboration(id)로
merge → validate(checks는 argv 배열들의 목록) → apply를 호출한다. 충돌·검사 실패·외부
변경은 성공으로 숨기지 않는다. partial 상태는 status/recover로 확인하고 원본의 다른
편집을 덮지 않는다. 현재 macOS 쓰기 격리, API 및 Codex 실행을 지원하며 자기수리에는
적용하지 않는다. 상세 경계는 [설계 §12](../../docs/IBL_PARALLEL_EXECUTION_DESIGN_2026_10_22.md#12-2026-10-22-구현).

### 확정 코드의 위임 (2026-10-24)

`others:delegate{mode:"workflow",scope:"same"}`는 기존 자식 작업 접수와 상주 러너 큐를 공유하되,
원문·판본·inputs를 `tasks.delegation_context.ibl_request`에 보존한다. 대상 러너는 이 작업을
모델 메시지로 풀지 않고 기존 IBL 실행기에 전달한다. 호출자 제한과 대상 allowed_nodes를
교집합으로 적용하고 원 요청 주체·출처·순환 사슬·수리 작업공간을 유지한다.
결과는 보고 전에 같은 원장에 저장한다. 중복 배달은 저장 결과만 재보고하며, 시작 후 결과가
유실된 작업은 불명확 실패로 표시하고 자동 재실행하지 않는다. 코드 안의 명시 async 자식은
별도 접수증으로 조회하며 그 보고가 원 코드 작업을 AI 턴으로 다시 깨우지 않는다.
[구현 범위와 검증](../../docs/IBL_DISCOVERY_EXECUTION_REPAIR_DESIGN_2026_10_24.md#10-확정-코드-위임의-직접-실행-2026-10-24).
