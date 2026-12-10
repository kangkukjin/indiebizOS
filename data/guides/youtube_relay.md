# YouTube 탐색·조회·재생 (`limbs:youtube`) 가이드

공개 어휘는 `limbs:youtube` 하나다. op 생략 시 `search`이며 재생하지 않는다.
- 탐색: search(query 또는 queries, limit), channel(handle/url/channel_id).
- 조회: info/transcript/languages(url 또는 video_id), summarize(자막 요약·HTML 보고서).
- 재생·큐: play/add(query), skip/seek(position)/queue/stop.
- 파일·전달: download(url, output_path), relay(query/url, media).
조회·검색 결과의 반환 형식과 재생·저장의 효과는 op마다 다르다. 내 파일 음악 라이브러리는 `self:music`이다.

## 현재 곡 교체와 실행 후 관측

`play`는 이미 재생 중이면 기본적으로 대기열에 추가한다. 현재 곡을 바꿀 때는
`if_playing:"replace"`(audio 전용)를 명시한다. 새 음원 준비가 실패하면 기존 곡을 유지한다.
교체는 기존 대기열을 보존하고, 검색 후보가 더 있으면 그 뒤에 추가한다. 한 곡만 선택할 때는
`limit:1`(`count:1` 별칭)을 쓴다. 대기열도 비워야 한다면 `stop` 후 한 곡을 재생한다.

```ibl
[limbs:youtube]{op:"play",query:"김지연 찬바람이 불면",limit:1,if_playing:"replace"}
```

play/skip/stop의 `observation`은 `operation-effect/1` 계약이다. `status:confirmed`와
`scope:player_state`는 폰의 동일 playback_id에서 읽은 playing·position_seconds 관측이다.
`actual.queue_length`도 함께 반환하므로 같은 조건을 확인하려고 곧바로 queue를 다시 읽을
필요는 없다. `queue_membership`은 대기열 추가만 확인하고, PC의 `process_state`는 프로세스
생존·종료만 확인한다. 외부 앱/클라이언트는 `unsupported`이며 실제 재생으로 단정하지 않는다.
가청음·지속 재생·예약 시각의 미래 정지는 이 관측으로 증명되지 않는다.
`unknown`/`mismatch`이면 실제값과 이유를 읽고 판단한다. 확인 실패 때문에 변경을 자동 재전송하지 않는다.
원격 허브는 작업·대상·등록 세대를 결속하고 원문 참조를 보존한다. 구형 기기의 관측 필드 없는
성공 응답은 효과 확인으로 승격하지 않는다. 새 옵션은 해당 코드가 배포된 기기에서 사용한다.

## 폰 단독 재생

폰의 `limbs:youtube` 중 search/play/add/skip/seek/queue/stop은 폰에서 직접 실행한다. 검색·스트림
해석은 폰의 yt-dlp, JavaScript 계산은 네트워크·파일·앱 브리지가 없는 별도 WebView,
오디오 출력은 Android MediaPlayer다. PC 연결·허브 프록시가 필요하지 않다.

```ibl
[limbs:youtube]{op: "search", query: "재즈", limit: 3}
[limbs:youtube]{op: "play", query: "재즈", limit: 1}
[limbs:youtube]{op: "queue"}
[limbs:youtube]{op: "stop"}
[limbs:youtube]{op: "play", query: "https://www.youtube.com/watch?v=jNQXAC9IVRw", mode: "video"}
```

오디오는 기존 대기열·다음 곡·위치 이동을 사용한다. 라디오 등 다른 재생이 시작되면
이전 음악 대기열이 새 재생을 정지하거나 덮어쓰지 않는다. `play` 결과·`queue`의 `now_playing`이 주는
`playback_id`를 `stop`에 넘기면 그 재생이 현재일 때만 멈추고, 바뀌었으면 `stale:true`(현재 재생 불변)다.
곡이 바뀌면 재생 ID도 바뀐다 — 재생 ID는 한 곡의 재생이지 대기열 전체의 소유가 아니다. 영상은 폰의 유튜브 앱 또는
브라우저에 연다. `opened:true, playing:null, control:"external"`은 열기 결과이며
영상 재생 확인이 아니다. 외부 영상 앱의 정지·건너뛰기는 해당 앱에서 한다.

`self:music`는 폰이 접근 가능한 음악 폴더를 등록·스캔하고 폰의 `/music/stream`으로
재생한다. 시스템 공유 음악 폴더 접근은 Android 파일 권한에 따른다. PC의 라이브러리를
자동으로 가져오지 않는다. info/transcript/languages/channel/summarize/download/relay는 PC 전용이다.
폰의 IBL 호출은 이 op들을 허브로 위임한다. 허브가 없으면 실패를 알리며 폰에서 실행한 것으로 가장하지 않는다.

새 APK가 필요하다. Python 3.11(32비트)·3.12(64비트)에 yt-dlp 2026.08.19와
yt-dlp-ejs 0.8.0을 함께 고정한다. 이 결합의 사설 EJS 연동 API는 의존성 업데이트 때
회귀 확인이 필요하다. 오래된 Android WebView·로그인/지역 제한·제공자 변경의 실패는
성공으로 바꾸지 않는다. 실기기 설치·재생 검증 여부는 해당 변경의 커밋에 기록한다.

## 무엇인가
원격런처·폰 표면이 **유튜브에 직접 접속하지 않고** 유튜브 영상·음악을 보는 길.
맥이 yt-dlp 로 스트림 URL 을 해소하고, ffmpeg 이 그 URL 에서 받으면서(`-c copy`
리먹스, 재인코딩 0) 첫 바이트부터 fMP4 생방송으로 중계한다 — 같은 바이트가 캐시로
tee 되어(공개파일 스트리밍 트랜스코드 선례) 두 번째 재생부터는 캐시 직행(Range·seek 완전).

**mode:"client" 와의 차이**: client 는 googlevideo URL 을 클라이언트에 직접 주는데,
그 URL 은 해소한 맥의 IP 에 잠겨 있어 집 WiFi 밖(LTE)에선 재생이 죽는다(포털 tune
프록시와 같은 부류). relay 는 받는 쪽이 항상 맥 자신이라 표면이 어디에 있든 재생된다.

## 사용법
```
[limbs:youtube]{op: "relay", query: "아이유 밤편지", media: "audio"}          # 검색 → 소리만
[limbs:youtube]{op: "relay", query: "여행 브이로그", media: "video", count: 6} # 검색 → 영상
[limbs:youtube]{op: "relay", query: "https://youtu.be/…", media: "video"}     # URL 직접
```
- 통화: `{success, media, items:[{title, channel, duration, video_id, stream, thumb, is_video}]}`
- **relay 자체는 검색만 하므로 즉답**(대기 0). 해소+ffmpeg 는 표면이 `stream`
  (`/yt/relay/<video_id>?kind=audio|video`)을 무는 순간(재생 버튼) 시작된다.
- 실측: 첫 바이트 ~2초(해소 포함), 4분 영상 완주 캐시 ~30초. 캐시 직행 ~5ms.

## 서빙 면 (backend/surface/api_ytrelay.py)
- `GET /yt/relay/{video_id}?kind=audio|video` — 캐시 있으면 FileResponse(Range 206),
  없으면 생방송(`X-Transcode-Live: 1`, no-store) + 파이썬 tee → 완주 시 faststart 리먹스.
- 시청 중단 시에도 데몬 스레드가 마저 받아 캐시를 완성한다(thumbnails.detach 재사용).
- 캐시: `data/youtube_cache/<id>.<kind>.mp4`, 5GB 상한 LRU(재생 시 mtime 터치).
- 인증: 로컬 신뢰 — 외부는 런처 세션(`/music/stream` 동급, is_public 등록 금지).
- 회원 대화창(2026-12-10): `[limbs:youtube]{op:"play"}` 를 회원이 부르면 `youtube_member` 가 허브에서 곡을 찾고
  그 곡 하나·6시간짜리 열쇠를 만들어 `GET /m/talk/play/<열쇠>`(열쇠가 곧 인증, 주인 시청 기록에는 안 남김)를
  대화창에 보낸다. 다른 회원 기기는 아직 안 된다(상대 주소를 받을 재생기가 없음).
- duration 패치: yt-dlp 의 총 길이를 fMP4 init(mvhd·tkhd·mdhd)에 박아 생방송에서도
  시크바에 총 길이가 정확히 보인다.

> 앱 표면(▶️ 유튜브 yttv 계기)과 `op:feed/watch/history` 는 2026-09-05 은퇴했다.
> 릴레이 자체는 `[limbs:youtube]{op:"relay"}` 로 살아 있다(아래).

## 적응형 재생 (HLS — 기본 경로, 넷플릭스식)
`/yt/hls/{video_id}/master.m3u8` — **유튜브의 화질 사다리(avc1 144~1080p DASH)를
재인코딩 없이 byterange HLS 로 묶는다**: 각 스트림이 ftyp+moov(init)+sidx(조각
색인)+moof… 구조(실측)라 sidx 만 파싱하면 EXT-X-MAP+EXT-X-BYTERANGE 플레이리스트가
나오고, 세그먼트는 googlevideo 로 Range 그대로 중계. hls.js 가 조각마다 회선을 재서
화질을 자동 전환(느린 회선=화질만 내려가고 안 멈춤 / 빠른 회선=1080p — 실측 localhost
에서 1080 렁 자동 선택).
- 통화 `stream_hls` + media_player `src_hls` 어휘. 우선순위: hls.js > 사파리 네이티브
  HLS > 프로그레시브(src, 느린 회선이면 src_low). 원격 렌더러=video[data-hls]
  MutationObserver 하이드레이션, 데스크탑=HlsVideo 컴포넌트(CDN hls.js).
- lazy 계약 유지: autoStartLoad:false + play 이벤트에 startLoad.
- ★★yt-dlp 를 최신으로 유지할 것 — 2026.02 판은 유튜브 정책 변화로 **360p 결합 포맷
  하나만** 받았다(사다리 전멸, "원본"이 사실 360p였음). 2026.07 판으로 갱신하니 전
  사다리 복구(실측). 화질 저하 신고가 오면 렁 수부터 실측.
- HLS 경로는 캐시 tee 없음(조각 스프 — 재시청 캐시는 프로그레시브 경로의 것).
- **로컬 파일(NAS·공개파일)도 같은 방식으로 확장됨**(2026-08-04): 사다리를 우리가
  만든다 — `backend/base/hls_ladder.py`(렌디션=전역 sidx fMP4 한 파일, 요청 기반 빌드),
  공개파일 `/showcase/hls/…`·NAS `/nas/hls/…`. 상세는 public-files 패키지 guide.md.

## 저대역 (테슬라 등 느린 회선 — 프로그레시브 폴백용)
`?q=low` = **유튜브가 이미 만들어 둔 ≤480p 판을 고르는 것**(-c copy 리먹스 그대로 —
공개파일 저대역과 달리 로컬 재인코딩이 없다). 증상="소리는 나오는데 화면 정지"
(1.4Mbps 회선에 1080p 3-5Mbps → 비디오 버퍼만 굶음, 테슬라 실차 실측).
- 통화의 `stream_low` 필드 + media_player `src_low` 렌더러 어휘: 표면이
  navigator.connection(downlink<3 또는 rtt>250)으로 자동 선택. 캐시 슬롯 분리
  (`<id>.video.low.mp4`) — 같은 슬롯이면 저화질이 데스크탑을 오염. 오디오는 q 무시.
- 좋은 WiFi 의 테슬라가 원본을 받았는데도 정지하면(디코드 한계 부류) 수동 토글 후속.

## 함정
- **긴 영상(1시간+)이 시작 안 됨·곡이 끝 전에 잘려 캐시됨**(2026-12-10 수리): 소리만 내보낼 땐
  `frag_keyframe` 가 조각을 못 끊어 ffmpeg 이 원본을 다 받은 뒤에야 내보냈다(짧은 곡은 1초 안에
  다 받아 가려짐) → 오디오는 `-frag_duration 1000000`. 그러면 듣는 쪽 속도가 유튜브 받기를
  늦춰 연결이 끊기므로, 받기는 `_Download` 스레드가 전속력으로 `.part` 에 쓰고 듣는 쪽은 그
  파일을 따라 읽는다. 시험: `backend/test_ytrelay_download.py`.
- ★**낡은 yt-dlp = 전면 무음/502**(2026-08-26 실측, 진단에 30분 태운 부류): 증상은
  "원격런처에서 음악을 틀면 소리가 안 남", 실체는 `/yt/relay` 가 502
  `릴레이 시작 실패 (ffmpeg)`. 원인은 yt-dlp 2026.07.04 가 ANDROID_VR 클라이언트로
  해소한 googlevideo URL 이 **앞 1MiB 만 주고 그 뒤는 403** 이었던 것(열린
  `Range: bytes=0-` 는 첫 요청부터 403 → ffmpeg 이 입력을 못 연다). 조각을 나눠 받아도
  누적 1MiB 에서 막히므로 릴레이·HLS 어느 경로로도 우회 불가 — **유일한 해결은
  `.venv/bin/python -m pip install -U yt-dlp`**(2026.08.19 로 올리니 visionos 클라이언트로
  바뀌며 즉시 복구, 실측). yt-dlp 갱신은 **백엔드 재기동 후에야** 반영된다(모듈이
  메모리에 남는다). 화질 저하뿐 아니라 **무음도 yt-dlp 신선도부터 의심**할 것.
- **옛 영상(2005년대)은 결합 포맷 하나뿐** — audio 포맷 문자열에 `/best` 폴백이 없으면
  "Requested format is not available"(실측 jNQXAC9IVRw). 결합 입력이어도 오디오 경로는
  `-vn` 이라 무해.
- 오디오 copy 는 acodec 이 mp4a(aac)일 때만 — 아니면 AAC 재인코딩 폴백(드묾, 오디오라 빠름).
- 해소 결과는 45분 메모리 캐시 — 부패 시(스트림 첫 바이트 실패) 자동 무효화 후 502,
  다음 요청이 재해소.
- 생방송 중엔 seek 불가(Range 없음) — 캐시 완성 후 재로드하면 완전 seek. 짧은 대기라
  오프셋 스트림(t=)은 만들지 않았다(공개파일과 달리 원본이 이미 짧은 유튜브 클립).
