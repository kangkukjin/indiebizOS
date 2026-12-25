---
title: 원격 접속
scope: Cloudflare Tunnel, 원격 Finder/런처, 세션 인증, 상주 PC·폰 손발, 미디어 연결, NAS 연동
owner_code: api_tunnel.py, api_nas.py, api_launcher_web.py, launcher_surface_remote.py, launcher_react.py, nas_*.py
last_updated: 2026-12-25
see_also: [architecture.md, technical.md, ibl.md]
---

# 원격 접근 시스템 (Remote Access)

IndieBiz OS의 원격 접근 시스템입니다. Cloudflare Tunnel을 통해 외부에서 안전하게 홈 서버를 제어하고 파일에 접근할 수 있습니다.

## 개요

### 두 가지 원격 기능

| 기능 | 경로 | 목적 |
|-----|------|------|
| **원격 Finder** | `/nas/app` | 파일 탐색, 동영상 스트리밍, 다운로드 |
| **원격 런처** | `/launcher/app` | 간결한 원격 전용 화면의 자율주행·조종실·앱·공유창고와 검색 브라우저 |

각 기능은 **별도의 비밀번호**로 독립적으로 활성화할 수 있습니다.

### 등록 PC의 화면 공유

조종실 **손발 → PC → 화면 공유**는 설치된 상주 헬퍼를 통해 별도 제어 창을 연다.
원격 런처에서도 **조종실 → 손발 → 화면 공유**로 같은 화면을 새 탭에서 연다.
등록된 PC·폰 중 연결 중이고 제어가 허용된 장치에서 사용할 수 있으며, 기존 런처 로그인으로
화면 조회·입력을 인증한다. 중앙 PC에서 이미 화면 공유가 되는 장치는 추가 설치 없이 사용한다.
스마트폰의 화면 터치는 포인터 조작만 하며 로컬 키보드를 열지 않는다. 글을 쓰려면 원격 화면의
입력 위치를 선택하고 상단 **문자 입력**의 입력창에서 작성한 뒤 **보내기**를 누른다.
Mac·Windows·Linux에서 동일하며, 터미널 작업창과 경로 선택 창은 없다.
헬퍼가 중앙의 내부망 TLS 후보를 먼저 시도하고 실패하면 기존 외부 WSS 터널을 쓴다.
PC별 Cloudflare/VNC 설정은 필요 없다. 이전 Mac 전용 `/remote-pcs/desktop` 설정은
호환용 저장 API로 남지만 새 버튼은 이 설정을 사용하지 않는다. 기존 별도 터널은 자동 삭제하지 않는다.

기존 PC는 **헬퍼 교체**, 새 PC는 USB 설치 후 해당 OS의 화면·입력 권한을 허용한다.
현재 로그인한 그래픽 세션을 공유하며 Windows UAC 보안 데스크톱은 로컬 승인이 필요하다.
Mac 전체 디스크 접근과 Linux Wayland 포털 승인은 해당 OS가 관리한다.
AI 셸은 `elevate:true`로 이번 명령의 관리자 인증을 요청할 수 있다. 비밀번호는 OS에서 입력한다.

영상·입력은 별도 WebSocket으로 전달하고 기록하지 않는다. 새 소비자는 짧은 단절에서 연결 세대와 유예를 확인해 복구하고, 명시 종료·해제 시 제어를 종료한다.
Electron 창 연결 코드를 바꾼 경우 앱 재시작이 필요하다.
구체적인 플랫폼 구현·제약은 `helper/README.md`의 화면 공유·관리자 명령 절을 따른다.

Windows·Mac·Linux 헬퍼와 Android 앱은 새 버전에서 바이너리 파일 전송과 짧은 화면 단절 복구를 협상한다. 구형 소비자는 기존 경로를 유지한다. PC·Android의 화면 품질 조절 방식과 실제 배포·검증 범위는
[원격 하드웨어 연결 수리 기록](../../docs/REMOTE_HARDWARE_TRANSPORT_REPAIR_2026_10_31.md#11-구현과-적용-기록-2026-10-31)을 따른다. 기기별 헬퍼·앱 업데이트가 필요하다.

**홈 화면 설치(2026-07-21)**: 둘 다 웹 앱 매니페스트를 실어서 "홈 화면에 추가"하면 각자 아이콘·이름을 가진
앱이 된다(런처 / **IBFind**). 스토어도 서명도 플랫폼별 빌드도 없다. 서비스워커는 **아무것도 캐시하지 않는다** —
둘 다 내가 소유한 기계의 라이브 뷰라서.
원격 런처는 세로 고정 없이 가로·세로 방향을 허용한다(`orientation:any`). 기기의 자동 회전
설정을 따르며, 기존 홈 화면 설치본은 브라우저가 새 매니페스트를 반영한 뒤 적용된다.

**앱별 설치 버튼**(2026-12-13) — 외부 회원에게는 회원 대화창 `/m/talk` 주소만 전달한다.
원격 런처 `/launcher/app`·IBFind `/nas/app`·개인 포털 `/h/<slug>/`은 각 주소에서 따로 설치한다.
각 페이지의 **앱 설치**는 그 문서의 매니페스트만 사용한다. 브라우저가 설치창을 제공하지 않으면
**앱 설치 방법**을 누른다. 아이폰의 회원 대화창은 홈 화면에 추가한 뒤 앱에서 등록한다.
설치로 회원 기기 승인·원격 로그인·포털 열람 권한이 바뀌지 않는다.

> **참고 — 원격 접근 ≠ 공개 표면**: 위 두 기능은 *나 자신*이 외부에서 내 시스템을 원격 제어하는
> 리모컨이다(비밀번호 필수). 이와 별개로 2026-07부터 *남*이 브라우저로 닿는 **공개 표면 가족**이
> 있다 — 개인 포털 `/h/`·공개 파일 `/s/`·가족신문 `/n/`·게시판 `/b/`·정기보고 `/r/`·공개 면 `/p/`. 이들은
> `public-files` Cloudflare Worker가 경로 접두로 분기해 터널로 맥에 서빙하며(레벨/로그인 기반),
> 별도 문서는 [communication.md](communication.md) "공개 표면 — 커뮤니티당 노드 하나" 참조.

### 화면 공유와 공용 제어 드라이버

PC·폰의 OS 설정과 상태는 화면 공유 없이 `PC제어`·`Android제어`의 공용 실행 경로로 다룬다.
본체 PC는 `__local__`, 원격 기기는 등록 목록의 실제 `device_id`를 명시한다.
미접속·사용 중지·미지원 기기는 전송 전에 거절하고, 접수 뒤 미확인은 원 접수증으로 확인한다.
Android UI는 `ui_contract:1` APK·접근성 권한·전면 동작의 화면 문맥이 필요하다.
앱 화면의 요소 찾기·조건 대기(`ui_find`·`ui_wait`)·목록 수집(`ui_read_list`)·알림 답장 검토와
`Android연속제어`(한 앱 1~8단계 묶음)는 등록 정보의 `ui_query`·`ui_list`·`sequence`·`notification_reply`
능력을 신고한 APK에서만 접수하며(2026-12-15), 폰의 **AI 제어 관리**에서 소유자가 허용한 앱에만 닿는다.
새 앱의 자동 탭 경로는 폰에서 사용자가 계획을 승인해야 쓰고, 알림 답장은 폰에서 사람이 보내거나 거절한다.
[화면 탐색과 연속 제어](../guides/android_control.md#화면-탐색과-연속-제어)
패키지 reload만으로 APK나 헬퍼를 갱신할 수 없다. Windows Chrome 제어는 전용 CDP 프로필이며,
사용자의 일반 Chrome 탭에 연결하는 기능과 구분한다.
[대상별 제어 경로·검증 범위](architecture.md#조작면-제어-드라이버).

### IndieBiz OS 없는 네트워크 기기도 손발이다

조종실 **손발 → 네트워크 기기 등록**은 기기 자체의 API로 제어하는 TV를 같은 목록에 등록한다.
`adapter=network-api`는 PC 헬퍼나 폰 IBL 엔진을 갖지 않는다. 허브가 등록된 주소로 공용
스크립트를 실행한다. 현재 Samsung Tizen 드라이버와 TV 컨트롤 앱을 제공하며 상세 계약은
[tv_control.md](../guides/tv_control.md)에 있다. 연결 설정·토큰은 비공개 손발 원장에만 저장한다.
장치 소개에는 이름·ID·종류·최근 응답 관측·가이드 포인터만 넣는다. 미응답은 전원 꺼짐이 아니다.

### 원격 PC·폰을 실행 대상으로 쓰기

브라우저에서 내 시스템을 조종하는 원격 런처와, 내 시스템이 등록 기기에 작업을 보내는 손발 연결은 방향이 다르다.

| 연결 | 실행 위치 | 시작 방법 |
| --- | --- | --- |
| 원격 런처/Finder | 허브 PC | 브라우저에서 소유자 세션 로그인 |
| 상주 PC 손발 | 등록 PC의 사용자 세션 | 조종실에서 준비한 USB 폴더로 헬퍼 최초 설치·등록 |
| Android 손발 | 폰의 자체 IBL 엔진 | `phone-companion/scripts/setup_phone.sh --limb <이름>`으로 USB 최초 등록 |

Windows에서 사용자 세션 헬퍼와 무인 관리 서비스를 같은 PC의 통로로 연결하면 조종실에 손발 하나로 표시된다. 화면·오디오는 사용자 세션이 맡고, 권한 상승을 요청한 배경 셸은 연결된 관리 서비스를 쓸 수 있다. 작업 접수증에 실행 통로와 계정이 남는다. [헬퍼 설치와 통로 연결](../../helper/README.md)

상주 PC의 완료 사건은 디스크에 기록한 뒤 명령 수신과 독립적인 HTTP 경로로 보고한다. 구형 허브는 기존 sync 보고를 유지한다. 등록된 Samsung TV는 검증된 설치 드라이버의 전경 호출에서 허브가 연결을 재사용하며, 매 호출·키 전송 전에 등록·권한·취소를 확인한다. 연결 수명과 배포 상태는 [하드웨어 연결 개선 기록](../../docs/HARDWARE_CONNECTION_LATENCY_DESIGN_2026_10_25.md#9-구현-기록-2026-10-25)을 따른다.

사용자 요청의 PC 헬퍼 교체는 `[self:limb]{op:"update",target:"PC 이름 또는 device_id"}`와 조종실 버튼이 같은 중앙 배포 절차를 호출한다. 접수·재시작과 목표 실행파일 지문의 재접속 확인을 구분한다. [헬퍼 업데이트 가이드](../../helper/README.md#사용자-요청의-헬퍼-업데이트).

상주 PC는 USB를 빼도 사용자 로그인 때 다시 연결한다. Windows 신규 설치는 HKCU Run을 쓰고 기존 예약 작업 설치는 유지한다. 최소 연결에는 선택 미디어 설치가 필요하지 않다. 미디어 도구 누락이나 자동 시작 설정 경고는 현재 연결과 구분해 로컬 관리 화면·중앙의 능력 보고에서 확인한다. 구형 설치는 헬퍼 교체가 필요하다. [설치와 OS별 조건](../../helper/README.md).

AI의 원격 실행은 대상 device_id·workspace·작업 접수증을 보존한다. 시간 초과는 실행 실패와 다르므로 같은 접수증으로 회수한다. Windows 출력은 새 헬퍼에서 UTF-8 경로를 사용하고, 셸 인용·종료 코드·부팅 확인은 [원격 PC 설정 검증](../../docs/REMOTE_PC_SETUP_VERIFICATION.md)을 따른다. 폰에는 `op:ibl` 또는 info에서 계약1을 확인한 뒤 `op:shell/python`을 보낸다. 폰은 별도 프로세스의 앱 UID로 실행하며 원격 참조를 중앙 참조처럼 읽지 않는다. [원격폰 기능 범위](../guides/remote_phone.md).

폰의 문서를 읽으려면 Android 앱에서 **폴더 읽기 허용**을 누르고 시스템 선택기에서 폴더를 고른다. 앱은 선택한 폴더의 읽기 권한을 보존한다. 폰의 Python 모듈 `phone_document_folders`에서 `readable_folders()`로 승인된 폴더를 찾고, `folder_documents(folder)`가 돌려준 문서 ID를 `open_document(folder, document_id)`에 넘겨 읽는다.

중앙 AI의 `connected_limbs`는 장치 이름·ID·OS·종류·어댑터, 기기가 능력 보고로 신고한 몸(`body` — 응답하는 IndieBiz OS)과
헬퍼 수준 실행 수단(`own`), 사용자가 알려준 배치·용도와 공유 드라이버 참조를 소개한다. `body`가 있는 기기에는 IBL 문장을
보내 그 몸이 실행하게 하는 것이 기본 통로다. 사용자 설명은 등록 원장의 `registration.context`에 보관하며,
소유자 API `PUT /remote-pcs/context`의 `{target, context}`로 수정한다(1000자 이내).
장치의 주기적인 능력 보고와 별도이므로 재접속해도 설명이 유지된다. 설명이 있는 장치는 미접속·
중지 상태여도 목록에 남고, 폐기·제거·만료·초대·회원 장치는 기존 기준대로 제외한다.
소개는 limbs 어휘를 가진 소유자 맥락에만 주입한다. 현재 접속·중지·권한·설치 판본은 소개에 싣지
않으며, 등록된 대상의 상세는 `[self:limb]{op:"list",limb:"이름 또는 device_id"}`로 조회한다.
`target` 인자는 장치 상세가 아니라 관측 목록 조회다. 호출 계약은 공통 드라이버의 가이드 참조와
기존 describe에서 읽고, 실제 실행 단계의 권한·상태·결과 검증을 유지한다.
위치·스피커·TV·프린터 연결 등의 사용자 설명은 현재 출력 경로나 실시간 위치를 보장하지 않는다.
개인 장치 설명이 들어 있는 자격 원장은 Git에 넣지 않는다.

원격 기기의 기본 제어를 앱에서 분리하고, 자원 참조·원자적 능력·효과 확인을 공통 계약으로
연결하는 후속 설계는 [원격 하드웨어의 원자적 능력](../../docs/DEVICE_ATOMIC_CAPABILITIES_DESIGN_2026_10_17.md)을
따른다. **설계 제안이며 미구현**이다. 현재 사용 가능한 op와 권한은 위의 현행 가이드를 따른다.

### 미디어와 폰 단독 재생

일반 음성·영상 통화는 상대 수락, 등록 손발의 카메라·마이크·스피커·재생은 확장관계 자격을 사용한다. 제어는 기존 `미디어세션` 스크립트와 통화 창·장치 패널을 거치고, 영상·음성은 WebRTC로 전달한다. 폰 영상은 화면이 준비되지 않으면 로컬 조작을 요청하고 실제 첫 프레임 전에는 재생 성공으로 처리하지 않는다. 원격 화면 공유 권한과 미디어 통화 자격을 혼용하지 않는다. [미디어 가이드](../guides/media_session.md) · [구현·인수 상태](../../docs/MEDIA_COMMUNICATION_DESIGN_2026_10_13.md).

폰 네이티브의 유튜브 검색·음악 재생은 폰 자체에서 실행하는 별도 경로다. 영상은 외부 유튜브 앱/브라우저에 열며 재생 확인·정지 제어를 제공하지 않는다. 원격 런처의 PC 릴레이와 구분한다. [폰 단독 재생과 PC 릴레이](../guides/youtube_relay.md).

### 핵심 특징
- **Cloudflare Tunnel**: 포트 포워딩/DDNS 없이 안전한 외부 접근
- **자동 SSL**: Cloudflare가 HTTPS 인증서 자동 관리
- **세션 인증**: 기능별 독립적인 비밀번호 및 세션 관리
- **경로 보호**: 허용된 경로만 접근 가능 (원격 Finder)

### 활용 예시

**개인 NAS로 활용 (원격 Finder)**
- 집에 미니 PC를 두고, 외출 중 스마트폰으로 파일 탐색/동영상 스트리밍
- 여행 중에도 집 PC에 저장된 영화나 사진을 바로 감상
- 별도의 NAS 장비 없이 기존 PC로 개인 클라우드 구축

**원격 AI 서버로 활용 (원격 런처)**
- 외출 중 스마트폰에서 모든 프로젝트 에이전트에게 질문/지시
- 투자 에이전트에게 시장 분석 요청, 법률 에이전트에게 법령 검색 등
- 스위치 한 번 터치로 뉴스 수집, 리포트 생성 등 자동화 작업 실행
- 집 PC의 AI 에이전트 전체를 원격으로 구동하는 개인 AI 서버

### 표면 분리 — 원격 런처(PC의 일부)와 폰 네이티브(독립 시스템)

- `/launcher/app`은 `launcher_surface_remote.py`가 조립하는 간결한 원격 전용 HTML 화면이다. 위쪽 네 탭과 목록→대화/계기 이동을 사용하며 데스크톱 React 빌드가 있어도 이 화면을 제공한다. 2026-09-11 사용자 선택으로 기존 원격 런처를 기본 복구했다. 당시 화면 이후 추가된 사진 첨부·주행기록과 현재 API 호환 수리는 유지한다.
- HTTP/WS의 원격 세션 인증과 HttpOnly 쿠키는 유지한다. 로그인 뒤 같은 origin의 API를 사용한다. `/launcher/lite`는 기존 구형 기기 주소의 호환을 위해 남아 있지만 기본 화면에서 버전 선택을 요구하지 않는다. `/launcher/ui/` 정적 자산 경계도 유지하며, 기본 런처는 React 번들에 의존하지 않는다.
- 폰 `launcher_surface_phone.py`와 포털 회원용 `get_launcher_webapp_html()`은 기존 HTML 조립 계약을 유지한다. 기질은 `backend/surface/launcher_app_{common,warehouse,autopilot,manual,appmode}.py`와 셸 조각이다. 회원용 실행 권한을 소유자 React 셸로 우회하지 않는다.
- 폰 조종실은 **로컬 완결**(`/ibl/translate`·`validate`·`distill`·`actions/catalog`) — 옛 '리모컨' 프록시는 은퇴했다. 폰은 자기 어휘(자기 사전)만 컴파일한다.

### 결과는 *어느 표면이 물었나* 로 착지한다

주소록·건강·재무의 `/business/sync/*`, `/health/sync/*`, `/finance/sync/*`는 `sync_exchange`의 공통 스냅샷 교환 절차를 사용한다. 직접 스냅샷과 `{data: ...}` 봉투를 모두 받으며, 형식 확인→도메인 병합→최신 스냅샷 반환 순서다. LWW·tombstone·이미지/소유자 해소는 각 도메인 병합기가 맡는다. 이 URL들은 계속 원격 세션 인증 뒤에 있으며 공개 자산 경로가 아니다.

실행한 몸이 아니라 **요청한 표면**이 착지점을 정한다 — 폰 브라우저에서 누른 재생은 폰에서 나고, 데스크탑에서
누르면 그 기계에서 난다(명시 `mode` 는 여전히 우선). 다운로드는 손에 든 기기로 떨어진다.
★반대 방향(브라우저→PC)으로 같은 축을 태우려던 **clipbox** 는 2026-07-28 철회됐다 — '폰으로'는 종전 푸시 큐를 그대로 쓴다.

### 몸의 주소는 파생된다 (2026-07-21)

원격 런처·파인더 주소를 파일마다 설정해 두지 않는다. **창고가 실제로 서빙하는 얼굴**에서 `origin_host()` 가
파생하고(권위=`public_face.provider`, Cloudflare ↔ Tailscale 전환을 따라감), 인증 게이트는 **fail-closed**
(미등록 호스트=외부 취급, 프록시 신호를 `Host` 보다 먼저 읽는다 — cloudflared 가 Host 를 재작성하므로).
Cloudflare 발급(`cdn_provision`)은 터널뿐 아니라 R2 캐시 Worker 까지 만든다.

### 원격 런처 ≠ 폰 네이티브 (구분)

여기 원격 런처는 **집 PC를 외부에서 조종하는 리모컨**이다 — 백엔드는 집 PC에서 돌고 터널로 노출된다. 원격 계기의 직접 IBL 요청은 `surface:"web"`을 전달해 기존 웹 재생·결과 착지 계약을 사용한다. 명시적으로 PC 클립보드를 지정한 전송 등은 그 목적지를 유지한다.

이와 별개로 **폰 네이티브**(`phone-companion/`)는 indiebizOS를 **폰에서 직접** 구동한다 — 온디바이스 Python 백엔드(Chaquopy)가 같은 launcher HTML을 폰 로컬(`127.0.0.1:8765`)로 서빙하고, 실제 IBL 엔진이 폰 안전 패키지를 로컬 실행한다(`host=phone-local`, 배지 숨김). 라디오는 mpv 대신 stream URL을 WebView(hls.js)로 돌려 **폰 스피커**로 재생. 능력 경계는 `runs_on` 태그 + `data/phone_manifest.json`로 강제(`ibl.md` 참조). 즉 "폰에서 모든 것"=폰 네이티브의 일, "집을 조종"=원격 런처의 일 — 두 모델을 섞지 않는다.

---

## 아키텍처

```
┌─────────────────────────────────────────────────────────────────┐
│                        외부 네트워크                              │
│                                                                  │
│  사용자 브라우저 ──► https://home.mydomain.com/nas/app          │
│                  └► https://home.mydomain.com/launcher/app      │
│                              │                                   │
└──────────────────────────────┼───────────────────────────────────┘
                               │ (Cloudflare Edge)
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                      Cloudflare Tunnel                           │
│                                                                  │
│  cloudflared tunnel run ◄──► Cloudflare 네트워크                │
│         │                                                        │
└─────────┼────────────────────────────────────────────────────────┘
          │ localhost:8765
          ▼
┌─────────────────────────────────────────────────────────────────┐
│                    IndieBiz OS 백엔드                            │
│                      (FastAPI :8765)                            │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │ 원격 Finder (api_nas.py)        원격 런처 (api_launcher_web.py)   │
│  │                                                           │   │
│  │ /nas/auth/login - 로그인       /launcher/auth/login - 로그인    │
│  │ /nas/files      - 파일 목록     /launcher/app      - 웹 앱     │
│  │ /nas/file       - 스트리밍                                │   │
│  │ /nas/app        - 웹 앱        → 기존 API 호출:           │   │
│  │                                  /system-ai/chat          │   │
│  │                                  /projects/*/chat         │   │
│  │                                  /switches                │   │
│  └──────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

---

## 1. 원격 Finder

외부에서 홈 서버의 파일에 접근하고 동영상을 스트리밍합니다.

### 기능
- 폴더 탐색 (Finder 스타일 UI)
- 동영상 스트리밍 (구간 탐색 지원)
- 텍스트 파일 미리보기
- 파일 다운로드

### API 엔드포인트

| 엔드포인트 | 메서드 | 인증 | 설명 |
|-----------|--------|------|------|
| `/nas/config` | GET/PUT | - | 설정 조회/저장 |
| `/nas/auth/login` | POST | - | 로그인 → 세션 발급 |
| `/nas/auth/logout` | POST | ✓ | 로그아웃 |
| `/nas/files` | GET | ✓ | 파일/폴더 목록 |
| `/nas/file` | GET | ✓ | 파일 스트리밍 (Range 지원) |
| `/nas/text` | GET | ✓ | 텍스트 파일 (10MB 제한) |
| `/nas/app` | GET | - | 웹 앱 HTML |

### 설정 파일
경로: `data/nas_config.json`

```json
{
  "enabled": true,
  "password": "your_password",
  "allowed_paths": [
    "/Users/username/Videos",
    "/Users/username/Documents"
  ]
}
```

### 보안
- **경로 보호**: `allowed_paths`에 지정된 디렉토리만 접근 가능
- Path Traversal (`..`) 차단
- 심볼릭 링크 우회 방지

---

## 2. 원격 런처

외부에서 시스템 AI와 프로젝트 에이전트를 제어합니다.

### 기능
- **시스템 AI 채팅**: 자율주행 대화에서 현재 세션이 실행자에게 보내는 문맥 크기(토큰)를 확인한다. 발화 옆 복사 아이콘으로 사용자 메시지와 완료된 답변의 원문을 복사할 수 있다.
- **프로젝트 에이전트 채팅**: 개별 프로젝트 AI와 대화
- **중간 답변** — 도구를 실행하기 전에 에이전트가 쓴 글은 최종 답변 앞에 남는다. 원격·경량 런처, 폰, 회원 대화창에서 대화를 다시 열어 읽을 수 있다. 최종 답변에 같은 문장이 있으면 한 번만 보인다. 중간 답변은 다음 질문의 대화 문맥에 추가하지 않는다.
- **에이전트의 질문에 답하기** — 시스템 AI·프로젝트 대화에서 선택지를 누르거나 직접 입력한 뒤 **응답 제출**을 누른다. 여러 질문은 각각 답한다. 일반 메시지 초안과 첨부는 그대로 둔다. 같은 세션을 다시 열면 아직 답하지 않은 질문을 볼 수 있다. 연구 주제에서는 마지막 에이전트 질문에 같은 주제로 답한다. 경량 런처는 시스템 AI 질문을 지원한다.
  - Codex가 작업 도중 보낸 비동기 질문은 작업을 멈추지 않고 답할 수 있다. 답을 제출하면 해당 작업에 추가 지시로 접수된다. 판본을 확인한 Codex·Claude Code에는 열린 연결로 바로 보내고, 그 밖에는 다음 모델 요청이나 도구 결과에 실어 전달한다. 작업이 정상적으로 끝난 뒤에도 최신 질문에 답하면 같은 세션에서 대화가 이어진다. 작업을 중단하거나 다음 요청을 시작하면 이전 질문의 선택창은 닫힌다.
  - 본체 PC와 원격 런처에서 연구 주제를 열면 조사 중에도 질문을 볼 수 있다. 답변은 그 주제의 진행 중인 작업에 전달된다. 작업이 정상 종료된 경우에는 같은 주제의 다음 메시지로 이어진다.
- **회원 대화창**은 ‘답변 대기 중’ 말풍선에 선택지와 직접 입력칸을 표시한다. **응답 제출**을 누르면 같은 회원 대화에서 작업을 이어간다. 선택지가 없는 일반 질문에는 아래 입력칸으로 답한다. 대화를 다시 열면 아직 답하지 않은 최신 질문의 선택지가 복원된다. 폰 자체 대화와 회원 대화는 각각 자기 대화 기록을 사용한다. PC의 프로젝트 질문은 원격 런처에서 그 프로젝트와 대화를 열어 확인한다.
- **스위치 실행**: 원클릭으로 자동화 작업 실행
- **조종실 정보**: 기존 모델 기어·주행기록·IBL 실행 아래, 맨 하단에 손발 기기/업데이트
  상태와 시스템 상태(IBL 건강·서비스·디스크)만 접이식으로 표시한다. 손발 목록은 펼칠 때
  조회하며 자동 조회는 로그인한 조종실이 보이는 동안만 수행한다. 조회 실패는 빈 기록과
  구분한다. 액티브 프로젝트·구조 문서·시스템 로그·몸 원장·기억 회상 검증·최근 실행
  패널은 원격 런처에 표시하지 않는다. 이 정보는 데스크톱 조종실에서 확인한다.
- **기어 모델 설정**: 조종실 맨 아래에서 경량·중급·고급 등급이 쓸 모델을 고른다. 원격런처는 허브의 티어 설정(`/system-ai`·`/midtier-ai`·`/lightweight-ai`)을 바꾸고, **폰 앱 조종실은 폰 몸 자신의 모델**을 바꾼다(2026-12-09, `phone_model_settings`). 폰은 이 몸에서 실제로 도는 제공자(DeepSeek·Google Gemini REST)만 고르게 하고, 모델은 제공자 목록 API 에서 제안한다. 키는 keys.json 이 넣은 환경 변수 그대로이며 화면에는 유무만 보인다. 폰의 설정 파일은 앱 갱신 때 새로 풀리는 엔진 트리 안에 있으므로, 고른 값은 `userdata/model_tiers/` 에도 남겨 부팅 때 다시 얹는다.
  일반 과제 원장의 관리 화면은 데스크톱에서도 제거됐으며 과거 기록은 주행기록에서 읽는다.

### API 엔드포인트

| 엔드포인트 | 메서드 | 인증 | 설명 |
|-----------|--------|------|------|
| `/launcher/config` | GET/POST | 외부 POST만 필요 | 설정 조회/저장 |
| `/launcher/auth/login` | POST | - | 로그인 → 세션 발급 |
| `/launcher/auth/logout` | POST | ✓ | 로그아웃 |
| `/launcher/app` | GET | - | 웹 앱 HTML (`launcher_surface_remote.py` 조립, no-store) |
| `/launcher/auth/session` | GET | - | 이 요청이 외부인지·세션이 유효한지 판정만 반환 |
| `/launcher/lite` | GET | - | 구형 기기용 경량 셸(ES5+XHR) — 데이터 API 는 세션 뒤 |
| `/launcher/ui/{path}` | GET | - | React 번들 정적 자산(허용 형식만) — 기본 런처는 쓰지 않음 |
| `/ibl/translate`·`/ibl/validate`·`/ibl/execute` | POST | ✓(외부만) | 조종실 — 자연어→IBL 번역·dry-run 검수·실행 |
| `/warehouse-feed/*` | GET/POST | ✓ | 공유창고 이웃 탭(피드·검색·리트윗) |
| `/launcher/instruments` | GET | ✓(외부만) | 앱 계기 매니페스트 — ibl_nodes.yaml의 `app:` 블록에서 자동 파생. 데스크탑(localhost)은 무인증, 터널 경유는 launcher 세션 필요 |

원격 런처 로그인은 발급 시점부터 7일간 유효하다. 백엔드가 재시작되어도 유지되며 사용 중에 만료 시각이 연장되지는 않는다. 브라우저의 Secure·HttpOnly 쿠키와 폰의 `X-Launcher-Session` 헤더에 같은 기준을 적용한다. 서버는 `data/tokens/launcher_sessions.db`에 세션 지문과 만료 시각만 저장한다. 로그아웃은 해당 세션을 폐기하고 비밀번호 변경 또는 런처 비활성화는 기존 세션을 모두 무효화한다.

WebSocket `/ws/chat/{client_id}`·`/ws/launcher`도 같은 원격 판정과 런처 세션을 사용한다. 접속 수락 전과 각 후속 메시지에서 검사하며, 세션 부재·로그아웃·검증 오류는 1008로 연결을 닫고 새 명령을 실행하지 않는다. HTTP 미들웨어만으로 WebSocket을 보호한다고 가정하지 않는다. 이미 승인된 배경 작업의 완주·기록은 기존 수명을 따른다.

### 설정 파일
런처 설정에서 원격 사용 여부와 비밀번호를 변경한다. `data/launcher_web_config.json`에는 활성 상태와 비밀번호 해시를 저장하며, 세션을 일괄 무효화할 때 `session_epoch`를 갱신한다.

### 웹 앱 기능 (표면 탭 4 + 앱 타일)
- **자율주행**: 시스템 AI/프로젝트 에이전트 채팅, 스위치 실행. **사진 첨부**는 시스템 AI 와 프로젝트 에이전트 공통이다(2026-10-04): `POST /projects/{p}/agents/{a}/command` 가 `images`(base64·media_type)를 받아 사용자 메시지에 저장하고 인지 스트림에 넘기며, 대화 조회가 그 경로를 돌려주고 `GET /conversations/{p}/image` 가 런처 인증 뒤 현재 프로젝트의 `images`와 `outputs`에 있는 그림을 내준다(폴더 이탈·비이미지는 403, 없으면 404). 대화 대상을 바꾸면 대기 중인 사진은 비운다.
- **대화 속 지도와 그림**은 원격런처와 회원 대화창이 함께 표시한다. 새 답변과 지난 대화의 `[MAP:…]`에서 경로선을 그리거나 장소를 표시한다. 지점을 누르면 이름이 보인다. 터치 화면에서 **지도 이동**을 누르면 한 손가락으로 지도를 움직일 수 있다. 배경 지도는 OpenStreetMap에서 불러오므로 인터넷 연결이 필요하다. 그림은 누르면 크게 열린다. 회원은 기기 서명을 거쳐 본인 파일의 상대경로만 읽는다.
- 대화창에서 **음성대화 시작**을 누르고 마이크를 허용한다. 안드로이드 브라우저에서는 HTTPS 원격 런처를 연다. 실시간 음성모델이 사람과 직접 대화하고, 실제 조회·실행이 필요한 말만 **그 창의 에이전트**에게 맡긴 뒤 결과의 핵심만 읽는다. 전체 답변은 대화에 남는다. 작업 중 추가 지시나 진행 조회가 가능하고, 화면을 떠나거나 음성대화를 종료해도 접수한 작업은 계속된다. 폰 대화 모드도 같은 길을 쓴다.
  - **음성 연결 준비**는 회원 대화창·원격런처·폰 대화모드·데스크톱이 공유한다. 음성 버튼을 쓸 수 있는 화면이 열리면 `prepareChatVoice`가 해당 대화의 설정 경로를 부른다. 모델 자동 선택이면 `launcher_chat_voice.connection_config`가 키를 보유한 몸에서 공급자 목록을 준비한다. 키를 빌리는 폰은 인증된 허브에 폰의 공급자를 전달한다. 마이크와 실제 음성 세션은 시작 버튼을 누른 뒤 연다. 연결 순서를 바꿀 때는 이 공통 경로와 폰·원격런처의 클릭 전후 회귀 시험을 함께 확인한다.
  - **누른 뒤 연결까지 걸리는 시간**(2026-12-12): 모델 목록 조회는 1초쯤 걸리고, 버튼을 누른 뒤의 연결 요청이 대개 그보다 먼저 허브에 닿는다(회원 대화창 허브 로그 실측 — 연결이 목록을 기다리고 있었다). 그래서 `_ModelListing.ready` 는 갱신이 아직 오는 중이면 같은 키로 직전에 받은 목록을 바로 준다. 목록은 누를 때마다 다시 받으므로 새 출시는 그다음 연결부터 잡히고, 사라진 모델은 `negotiate` 가 거절을 보고 목록을 다시 받아 고른다. 준비 없이 온 연결·30초 넘은 준비·다른 키는 예전처럼 그 자리에서 조회한다. 남는 시간은 공급자의 세션 생성(OpenAI 실측 1~2.8초)과 기기의 WebRTC 연결이다. 어디서 기다렸는지는 허브 로그에 남는다: 공용 음성 코드가 누른 때부터 각 구간이 끝난 시각을 재어 연결 직후 `/voice-ready` 로 보내고(실패해도 대화는 계속, 폰 대화 모드는 보내지 않음), 회원 대화창은 `[회원대화] … 음성 준비 3.5초 (누른 뒤 설정 0.2 · 마이크 0.4 · 연결 제안 0.5 · 허브 응답 2.6 · 연결 3.5)`, 주인 대화는 `[음성대화]` 의 같은 줄이다. 괄호 안은 누른 때부터 잰 누적 시각이고, `허브 응답` 과 `연결 제안` 의 차이에서 같은 연결의 `음성 연결 … (N초)`(허브가 공급자를 기다린 시간)를 빼면 기기↔허브 왕복이다.
  - **음성대화는 보던 대화에서 그대로**(2026-12-23 사용자 결정 — 2026-12-09 의 '어느 창에서 켜든 `대화` 프로젝트 새 세션'을 대신한다): 원격런처와 데스크톱은 음성을 켜도 화면·프로젝트·세션을 바꾸지 않는다. 시스템 AI 창이면 시스템 AI 와, 프로젝트 창이면 그 프로젝트의 에이전트와 같은 세션을 말로 이어 간다. 음성모델은 그 세션의 마지막 말 4개(글로 친 것 포함, 각 600자까지)를 받고, 그 세션에 작업이 있었으면 마지막 말 3개와 그 작업 상태를 받는다(`api_voice_chat._voice_history`). 다른 세션의 말은 빌리지 않는다. 맡긴 말과 답은 그 세션에 남으므로 음성을 끄고 글로 이어도 된다. 문맥을 비우고 시작하려면 '새 대화'를 누른다. 한 세션에서 오래 이어 가면 글 대화와 똑같이 실행 문맥이 쌓인다. 데스크톱 음성의 '음악 멈춰' 같은 재생 제어는 어느 창에서든 에이전트를 거치지 않고 이 기기의 재생기에 바로 쓴다(`chat_streams._voice_playback_reply`). `voice_project` 와 `POST /chat-sessions/voice-start` 는 폰 대화 모드가 폰 자신의 `대화` 프로젝트에 '새 대화'를 여는 길로만 남았다(허브에는 그 경로가 없다). PC 에 이미 있는 `대화` 프로젝트는 보통 프로젝트로 쓸 수 있다. 시험 = `backend/test_voice_same_conversation.py`, `test_remote_voice_project.py`, `test_chat_window.py`
  - **작업 이어 보기**(2026-12-12) 글로 맡긴 작업이 도는 중에 음성을 켜도 그 작업을 그대로 묻고 고칠 수 있다. 진행 질문은 선택한 작업을 조회한다. 진행 중 전달할 수 없는 후속 요청은 대화에 최대 5개까지 저장한다. 선행 작업이 정상 종료되면 순서대로 시작한다. 보류된 항목은 취소한 뒤 상황을 확인하고 다시 보낸다.
  - **폰 대화 모드 = 회원 대화창 구성**(2026-12-10 사용자 결정, 호출어 '바둑아' 폐지): 폰 앱 메뉴의 '대화모드'는 위에 **지난 대화·새 대화**, 가운데 대화창, 아래에 **대화 시작** 버튼과 글 입력창을 둔다(`frontend/surfaces/phone/`). 모드를 다시 열 때 직전에 보던 세션에 미답 질문이 있으면 그 세션으로 돌아간다. 그 밖의 경우와 '새 대화'는 `voice-start` 로 `대화` 프로젝트의 새 세션(빈 세션 재사용)을 열고, '대화 시작'은 **보고 있는 세션에서 이어 간다** — 지난 대화를 골라 말이나 글로 이어 물을 수 있다. 30초 동안 말이 없으면 연결을 닫고 대기하며, 다시 누르면 같은 대화로 이어진다. 앱 쪽(`ConversationAudio`)은 마이크 권한·화면 떠남 알림·시작음만 맡는다.
  - **음성모델이 받는 사실과 음성 구간의 흔적**(2026-12-10): 음성모델의 기본 지시(`launcher_chat_voice.VOICE_INSTRUCTIONS` — 원격런처·데스크톱·폰·회원 대화창이 같은 문장을 받고, 폰·회원은 뒤에 자기 사실 몇 문장을 덧붙인다)에 "사용자가 말해 둔 것·기록·파일·지난 대화는 백엔드의 에이전트가 갖고 있고 음성모델에는 없다"는 사실이 있다 — 기록해 둔 것을 물었는데 음성모델이 맡기지 않고 직접 "알 수 없다"고 답한 일(회원 대화창) 뒤에 넣었다. 턴이 되기 전의 음성 구간은 허브 로그에 남는다: 공용 음성 코드(`surfaces/shared/chat-voice.js`)가 음성으로 오간 말을 `/voice-said` 로 보내고(같은 사람의 이어진 말 한 덩이, 실패해도 대화는 계속), 주인 대화는 `POST /chat-sessions/{sid}/voice-said` → `[음성대화] … 음성 말 사용자|음성모델`, 맡긴 말은 `[음성대화] … 음성 분류 <종류>`, 회원 대화창은 `[회원대화]` 줄이다. 기록만 하고 대화에 저장하지 않는다. 폰 대화 모드는 말을 그 대화에 직접 저장하므로(`/voice-transcript`) 흔적을 따로 보내지 않는다. 음성 증상을 볼 때는 `음성 말` 뒤에 `음성 분류` 줄이 있는지부터 — 없으면 음성모델이 직접 답한 것이다. 폰 앱에 묶여 나가는 지시문·화면은 폰 앱을 다시 빌드해야 바뀐다.
  - **음성으로 맡긴 질문과 후속 답변**: 원격런처와 회원 대화창은 같은 음성 처리 코드를 쓴다. 위임된 질문과 사용자의 보충 답변은 같은 대화에 글로 입력한 것처럼 에이전트에게 전달한다. 공통 음성 지시문은 질문·부탁·지시를 첫 요청부터 에이전트에게 맡기고 실행 가능 여부도 에이전트가 판단하도록 한다. 인사·잡담처럼 요청이 없는 말에는 직접 호응하고 요청인지 모호하면 짧게 되묻는다. 위임 호출은 여전히 음성모델이 결정한다. 위임된 새 요청에는 현재 연결의 최근 전사(화자 표시, 문맥 2400자 이내)를 참고로 붙이고 이번 발화를 그대로 전달한다. 말로 한 약속은 접수나 저장의 증거가 아니다. 진행 조회·업무 수정·명시적 취소는 기존 작업 제어를 쓴다. 확인이 필요하면 기록과 이력을 보는 에이전트가 대화 안에서 묻고 음성모델이 그 답을 다시 맡긴다. 회원 요청은 이 과정 내내 회원 신원과 자료 범위를 따른다.
  - **스피커 소리가 되받아 적힌 말**(2026-12-12): 마이크는 에코 제거를 켜고 열지만, 기기가 놓치면 음성모델의 말이 사용자 쪽 전사에도 다시 나온다(회원 대화창 실측 — 그 문장이 사용자 발화로 맡겨지고 기억에도 남았다). 공용 음성 코드의 `withoutEcho` 가 맡기는 요청(이번 발화와 참고 전사)을 만들 때, 음성모델이 방금(2초 안) 한 말과 글자가 8자 이상 이어서 겹치는 사용자 쪽 전사를 뺀다. 사람도 방금 들은 이름을 되받아 말하므로 16자 이상 겹친 구간이 한 번이라도 있는 연결에서만 뺀다. 화면에 흘러가는 전사, 폰 대화에 저장되는 전사, `/voice-said` 흔적은 그대로다(조각이 오는 즉시 내보내 그때는 가릴 수 없다) — 허브 로그의 `음성 말` 줄에는 되받아 적힌 말이 그대로 보이고 `음성 분류 … 말=` 줄에는 뺀 뒤의 발화가 보인다. 음성모델 자신이 제 소리를 듣는 것은 이 처리로 막지 못한다. 시험 = `frontend/tests/phone-conversation.test.mjs`.
  - **음성모델 고르기**(2026-12-09): 설정 → **음성 대화** 탭에서 공급자(OpenAI GPT-Live · Google Gemini Live)·모델·목소리를 고른다. 정본은 허브의 `data/voice_settings.json`(`voice_settings`), 키는 `.env` 의 `OPENAI_API_KEY`·`GEMINI_API_KEY` 에만 산다. 모델을 비워 두면 키로 보이는 목록에서 가장 새 대화 모델을 고른다. 원격런처의 조종실 **음성 대화 모델** 칸도 같은 허브 설정을 고친다.
  - **폰은 자기 설정·자기 키로 직접 연결**(2026-12-09): 폰 앱 조종실의 **음성 대화 모델** 칸은 폰 자신의 설정(`userdata/voice_settings.json` — 앱 갱신에 지워지지 않음)을 고친다. 폰은 `filesDir/secrets/keys.json` 의 `OPENAI_API_KEY`·`GEMINI_API_KEY` 로 OpenAI SDP 협상·Gemini 임시 토큰을 스스로 만든다 — PC 가 꺼져 있어도 된다. 키는 조종실에서 넣거나 `provision_phone_keys.py`(이제 `OPENAI_API_KEY` 포함, 폰에서 넣은 키는 지우지 않고 .env 값이 이김)로 넣는다. 폰에 그 공급자 키가 없을 때만 인증된 런처에 **폰이 고른 공급자·모델·목소리**로 연결을 빌리며(`/chat-sessions/phone-voice` 의 `provider`·`model`·`voice`), 허브 키는 폰으로 오지 않는다.
  - **OpenAI**: 브라우저가 WebRTC 로 직접 연결하고 허브가 SDP 를 협상한다. 자동이면 `gpt-live-<버전>`을 높은 판부터 시도하고, 판이 모델·현재 목소리·클라이언트 위임을 거절하면 다음 판으로 내려간다(2026-11-24, `launcher_chat_voice.negotiate`). 맞는 판이 없으면 503, 키 인증·사용 권한·한도 문제는 각각 그 원인으로 알린다.
  - **Gemini**: 허브가 자기 키로 한 번만 쓰는 임시 토큰(`/v1beta/auth_tokens`)을 만들고 지시·`delegate` 함수·목소리·받아쓰기를 토큰에 잠근다. 브라우저는 키 없이 그 토큰으로 Live WebSocket 에 직접 연결해 16kHz PCM 을 올리고 24kHz PCM 을 재생한다. 위임은 함수 호출로 오고, 접수 사실은 그 호출의 응답(`SILENT`), 나중에 온 결과는 `[작업 상태 알림]` 입력으로 말하게 한다. 토큰 수명 30분·연결 수명 안내(`goAway`)가 오면 음성대화를 닫는다. 목소리는 다국어 기본(`Kore` 등)과 한국어 전용(`ko-kr-*`)을 고를 수 있다.
- **스케줄**: 반복 트리거 목록의 **📅 달력으로 보기**가 앱 화면의 일정 앱(calendar)으로 바로 넘어간다. 일정 앱이 없으면 버튼을 내지 않고, 꺼진 반복 일정은 달력에 그리지 않는다(2026-12-10).
- **조종실**: 자연어→IBL 번역 → dry-run 검수 → 실행 (+ 시스템 상태·모델 기어·주행기록·손발 스위치·설명 감사 재실행). 주행기록은 진행 중 주행도 보이며(펼쳐 두면 5초마다 재조회) 라운드·IBL 횟수를 표시하고 미측정은 글자로 밝힌다(2026-09-12, memory.md §3)
- **앱**: `app:` 블록에서 파생된 계기를 데스크탑과 같은 어휘로 렌더 (0토큰)
- **공유창고**: 내 창고 파인더(업로드·이동) + 이웃 탭(피드 카드·검색·리트윗·DM·인앱 파인더) + 이웃찾기 두 갈래(소개글 / 둘러보기)·📣 공개 추천 — 2026-07-29 데스크탑과 **파리티**(같은 API·같은 계약, 백엔드 신규 0)
- **포식(검색 브라우저)**: 표면 탭이 아니라 앱 표면의 홈 타일로 진입
- **언어 선택**(2026-10-01): 원격 런처도 데스크톱과 같은 카탈로그·번역 메모리·저장 키로 화면 언어를 바꾼다. 선택은 브라우저마다 유지되고, 번역 생성물이 낡았거나 깨졌으면 서버가 한국어 셸을 내준다. → `frontend/i18n/README.md`
- 문서·스프레드시트 앱의 편집 엔진은 PC 의 loopback 에만 열려 있어 원격 브라우저에서는 원형 편집을 제공하지 않는다.
- 다크 테마 UI · 모바일 반응형 · 홈 화면 설치(웹 앱 매니페스트, 캐시 없음)

---

## 사전 준비: Cloudflare 가입 및 설정

원격 접근을 사용하려면 **Cloudflare 계정**과 **도메인**이 필요합니다.

### 1단계: Cloudflare 계정 가입

1. **https://dash.cloudflare.com/sign-up** 접속
2. 이메일과 비밀번호 입력
3. 이메일 인증 완료
4. **무료(Free) 플랜** 선택 (Tunnel은 무료 제공)

### 2단계: workers.dev 서브도메인 활성화 (필수)

Cloudflare 가입 후 **Workers & Pages에 한 번 접속**해야 무료 서브도메인이 생성됩니다.

1. Cloudflare 대시보드 → **Workers & Pages** 클릭
2. 처음 접속하면 자동으로 서브도메인 생성됨
3. `username.workers.dev` 형태의 서브도메인 확인

> ⚠️ **참고**: workers.dev는 Workers/Pages 전용이라 Tunnel에 직접 사용할 수 없습니다.
> Tunnel을 사용하려면 아래 방법으로 **자체 도메인**이 필요합니다.

### 3단계: 도메인 추가 (Tunnel 사용 시 필요)

Cloudflare Tunnel을 사용하려면 **Cloudflare에 등록된 도메인**이 필요합니다.

#### 방법 A: 기존 도메인 이전 (권장)
1. Cloudflare 대시보드 → **Add a Site**
2. 보유한 도메인 입력 (예: `mydomain.com`)
3. **Free 플랜** 선택
4. DNS 레코드 스캔 확인
5. 도메인 등록기관(가비아, Namecheap 등)에서 **네임서버 변경**
   - Cloudflare가 제공하는 네임서버로 변경
   - 예: `xxx.ns.cloudflare.com`, `yyy.ns.cloudflare.com`
6. 네임서버 전파 대기 (최대 24시간, 보통 몇 시간)

#### 방법 B: Cloudflare에서 도메인 구매
1. Cloudflare 대시보드 → **Domain Registration** → **Register Domains**
2. 원하는 도메인 검색 및 구매 (원가로 제공, 마크업 없음)
3. 즉시 Cloudflare에 연동됨

#### 💡 도메인을 몰라도 됩니다!

에이전트가 `cf_zones_list` 도구로 등록된 도메인을 자동 조회합니다.
"원격 접근 설정해줘"라고만 하면 에이전트가 알아서 도메인을 찾습니다.

### 4단계: API 토큰 발급

시스템 AI가 Cloudflare를 제어하려면 **API 토큰**이 필요합니다.

1. **https://dash.cloudflare.com/profile/api-tokens** 접속
2. **Create Token** 클릭
3. **Edit Cloudflare Workers** 템플릿 선택 (또는 Custom Token)
4. 필요한 권한 추가:
   - `Zone:Zone:Read`
   - `Zone:DNS:Edit`
   - `Account:Cloudflare Tunnel:Edit`
   - `Account:Workers R2 Storage:Edit` (R2 사용 시)
   - `Account:Workers Scripts:Edit` (Workers 사용 시)
5. **Continue to summary** → **Create Token**
6. 생성된 토큰 복사 (⚠️ 한 번만 표시됨!)

### 5단계: Account ID 확인

1. Cloudflare 대시보드에서 아무 도메인 선택
2. 우측 하단 **API** 섹션에서 **Account ID** 복사

### 6단계: IndieBiz OS에 설정

시스템 AI에게 다음과 같이 요청:

```
Cloudflare API 토큰을 환경변수로 저장해줘.
토큰: [복사한 토큰]
Account ID: [복사한 Account ID]
```

또는 직접 `backend/.env` 파일에 추가:

```
CLOUDFLARE_API_TOKEN=your_api_token_here
CLOUDFLARE_ACCOUNT_ID=your_account_id_here
```

### 7단계: cloudflared 설치

터미널에서 직접 설치하거나, 시스템 AI에게 "cloudflared 설치해줘"라고 요청합니다.

```bash
# macOS (Homebrew)
brew install cloudflared

# macOS (직접 다운로드)
curl -L -o cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64.tgz
tar -xzf cloudflared
sudo mv cloudflared /usr/local/bin/

# Linux (Ubuntu/Debian)
curl -L -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i cloudflared.deb

# Linux (다른 배포판)
curl -L -o cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
chmod +x cloudflared
sudo mv cloudflared /usr/local/bin/
```

### 8단계: Cloudflare 로그인 (최초 1회)

```bash
cloudflared tunnel login
```

브라우저가 열리면:
1. Cloudflare 계정으로 로그인
2. 터널에 사용할 **도메인 선택**
3. 인증 완료 후 인증서가 자동 저장됨 (`~/.cloudflared/cert.pem`)

---

## 원격 접근 설정: 단계별 가이드

사전 준비(1~8단계)가 완료되면, 시스템 AI에게 명령하여 원격 접근을 설정합니다.

### 9단계: 환경변수 설정

시스템 AI에게 Cloudflare API 정보를 환경변수로 저장하도록 요청합니다.

**시스템 AI에게 입력:**
```
cloudflare 도구의 환경변수를 설정해줘.
CLOUDFLARE_API_TOKEN: [4단계에서 복사한 토큰]
CLOUDFLARE_ACCOUNT_ID: [5단계에서 복사한 Account ID]
```

**예시:**
```
cloudflare 도구의 환경변수를 설정해줘.
CLOUDFLARE_API_TOKEN: abc123xyz789...
CLOUDFLARE_ACCOUNT_ID: 1234567890abcdef
```

시스템 AI가 `backend/.env` 파일에 환경변수를 저장합니다.

### 10단계: IndieBiz OS 재시작

환경변수가 적용되도록 IndieBiz OS를 재시작합니다.

- 런처 창을 닫고 다시 실행
- 또는 터미널에서 백엔드 재시작 — 공식 경로는 재기동 제어자 `.venv/bin/python3 backend/api.py restart --wait`(2026-09-11 R1: 활성 작업의 종료를 기다린 뒤 한 현역만 교체, `docs/RESTART_COORDINATION_DESIGN_2026_09_11.md` §9)

### 11단계: 터널 설정

시스템 AI에게 터널 설정을 요청합니다. (프로젝트 생성 불필요)

**시스템 AI에게 입력:**
```
원격 접근 터널을 설정해줘.
```

**또는 도메인을 알면:**
```
home.mydomain.com 도메인으로 터널을 설정해줘.
```

시스템 AI가 자동으로:
1. `cf_api`로 등록된 도메인 목록 조회
2. 사용자에게 **기기 구분 이름** 질문 (예: "home", "office", "macbook")
3. bash로 `cloudflared tunnel create {터널이름}` 실행
4. bash로 `cloudflared tunnel route dns {터널이름} finder-{기기이름}.{도메인}` 실행
5. bash로 `cloudflared tunnel route dns {터널이름} launcher-{기기이름}.{도메인}` 실행
6. `~/.cloudflared/config.yml` 파일 생성
7. `data/tunnel_config.json`에 터널 이름, 호스트명 자동 저장

> 💡 **다중 PC 지원**: 같은 Cloudflare 계정에서 여러 PC에 터널을 설정할 수 있습니다.
> 기기 구분 이름으로 호스트명이 겹치지 않도록 합니다.
> 호스트명 충돌 시 자동으로 `-2`, `-3` 접미사를 붙여 재시도합니다.

### 12단계: 원격 Finder/런처 활성화

런처의 **설정** (안경 메뉴 → 설정)에서:

1. **원격 Finder 탭**
   - 활성화 토글 ON
   - 비밀번호 설정 (강력한 비밀번호 사용)
   - 접근 허용할 폴더 경로 추가 (폴더 아이콘 버튼으로 선택 또는 직접 입력)
   - 외부 접속 URL이 자동 표시됨 (터널 설정 완료 시)

2. **원격 런처 탭**
   - 활성화 토글 ON
   - 비밀번호 설정 (Finder와 다른 비밀번호 권장)
   - 외부 접속 URL이 자동 표시됨 (터널 설정 완료 시)

### 13단계: 터널 실행

런처의 **설정 → 터널 탭**에서 터널을 관리합니다.

1. **터널 탭** 선택 (구름 아이콘)
2. **터널 이름**: 11단계에서 자동 저장됨 (수동 입력도 가능)
3. **터널 실행 토글** ON → 터널 자동 실행
4. **자동 시작 토글** ON → IndieBiz OS 시작 시 터널 자동 실행

> 💡 **터널 실행 상태**: 토글 옆에 초록색 점이 표시되면 정상 실행 중

**수동 실행이 필요한 경우 (터미널):**
```bash
cloudflared tunnel run indiebiz
```

### 14단계: 접속 확인

브라우저에서 접속하여 정상 작동 확인:

- **원격 Finder**: `https://home.mydomain.com/nas/app`
- **원격 런처**: `https://home.mydomain.com/launcher/app`

---

## 요약: 처음부터 끝까지

| 단계 | 작업 | 위치 |
|-----|------|------|
| 1 | Cloudflare 계정 가입 | dash.cloudflare.com |
| 2 | workers.dev 서브도메인 활성화 | Workers & Pages 방문 |
| 3 | 도메인 추가 (Tunnel용) | Cloudflare 대시보드 |
| 4 | API 토큰 발급 | Cloudflare 프로필 |
| 5 | Account ID 확인 | Cloudflare 대시보드 |
| 6 | IndieBiz OS에 설정 | 또는 .env 직접 편집 |
| 7 | cloudflared 설치 | 터미널 |
| 8 | cloudflared tunnel login | 터미널 (최초 1회) |
| 9 | **시스템 AI에게 환경변수 설정 요청** | IndieBiz OS |
| 10 | IndieBiz OS 재시작 | - |
| 11 | **시스템 AI에게 "터널 설정해줘"** | IndieBiz OS |
| 12 | 원격 Finder/런처 활성화 | 설정 다이얼로그 |
| 13 | **터널 실행 토글 ON** | 설정 → 터널 탭 |
| 14 | 접속 확인 | 브라우저 |

---

## Cloudflare Tunnel 설정 (상세)

### 도구 패키지: cloudflare

`cf_api` 도구로 Cloudflare API를 호출하고, bash로 `cloudflared` CLI를 실행합니다.

#### API 호출 예시

```python
# 도메인 목록 조회
cf_api(method="GET", endpoint="/zones")

# 터널 목록 조회
cf_api(method="GET", endpoint="/accounts/{account_id}/cfd_tunnel")

# DNS 레코드 추가
cf_api(
    method="POST",
    endpoint="/zones/{zone_id}/dns_records",
    body={"type": "CNAME", "name": "home", "content": "tunnel-id.cfargotunnel.com", "proxied": True}
)
```

> 💡 `{account_id}`는 환경변수에서 자동 치환됩니다.

#### CLI 명령 (bash 실행)

```bash
# 터널 생성
cloudflared tunnel create {터널이름}

# DNS 라우팅 (기기 구분 이름 포함)
cloudflared tunnel route dns {터널이름} finder-{기기이름}.{도메인}
cloudflared tunnel route dns {터널이름} launcher-{기기이름}.{도메인}

# 터널 실행 (설정 UI 토글 사용 권장)
cloudflared --config ~/.cloudflared/config.yml tunnel run {터널이름}
```

### cloudflared 자동 감지

백엔드는 `is_cloudflared_installed()` 함수(`api_tunnel.py`)로 cloudflared 설치 여부를 자동 감지합니다.
- 시스템 PATH 및 일반적인 설치 경로(`/usr/local/bin`, `/opt/homebrew/bin` 등)에서 바이너리를 탐색
- 터널 상태 API(`/tunnel/status`)에서 `cloudflared_installed` 필드로 설치 여부 반환
- 미설치 시 터널 시작 요청이 설치 안내 메시지와 함께 거부됨

### finder_hostname / launcher_hostname 분리 설정

`tunnel_config.json`에서 Finder와 Launcher에 별도 호스트명을 지정할 수 있습니다.

```json
{
  "tunnel_name": "indiebiz",
  "finder_hostname": "finder-home.mydomain.com",
  "launcher_hostname": "launcher-home.mydomain.com"
}
```

- **분리 호스트명**: Finder와 Launcher가 각각 독립된 서브도메인을 가짐 (예: `finder-home.example.com`, `launcher-home.example.com`)
- **단일 호스트명**: `~/.cloudflared/config.yml`에서 하나의 호스트명이 포트 8765로 매핑되면 양쪽 모두 동일한 호스트명을 사용
- `parse_ingress_hostnames()` 함수가 config.yml의 ingress 규칙을 파싱하여 서비스 포트/경로/호스트명 키워드 기반으로 자동 분류

### CORS 자동 설정

`tunnel_config.json`의 `finder_hostname`, `launcher_hostname` 값이 백엔드 시작 시 CORS 허용 origin에 자동 추가됩니다. 별도 설정 불필요.

### 수동 설정

1. **cloudflared 설치**
   ```bash
   # macOS
   brew install cloudflared

   # Linux
   curl -L -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
   sudo dpkg -i cloudflared.deb
   ```

2. **Cloudflare 로그인** (최초 1회)
   ```bash
   cloudflared tunnel login
   # 브라우저에서 도메인 선택하여 인증
   ```

3. **터널 생성 및 라우팅**
   ```bash
   cloudflared tunnel create indiebiz
   cloudflared tunnel route dns indiebiz home.mydomain.com
   ```

4. **config.yml 생성**
   ```yaml
   # ~/.cloudflared/config.yml
   tunnel: {tunnel-id}
   credentials-file: ~/.cloudflared/{tunnel-id}.json

   ingress:
     - hostname: home.mydomain.com
       service: http://localhost:8765
     - service: http_status:404
   ```

5. **터널 실행**
   ```bash
   # 포그라운드
   cloudflared tunnel run indiebiz

   # 시스템 서비스로 등록 (부팅 시 자동 시작)
   sudo cloudflared service install
   ```

---

## 런처 설정 UI

**설정 → 원격 Finder / 원격 런처 탭**

각 탭에서:
- 활성화/비활성화 토글
- 비밀번호 설정
- 웹앱 URL 확인
- (원격 Finder만) 허용 경로 관리

---

## 시스템 통합

### 파일 위치

| 구분 | 파일 |
|-----|------|
| 원격 Finder 백엔드 | `backend/surface/api_nas.py` |
| 원격 런처 백엔드 | `backend/surface/api_launcher_web.py` |
| 터널 관리 백엔드 | `backend/surface/api_tunnel.py` |
| 프론트엔드 설정 | `frontend/src/components/launcher-components/dialogs/SettingsDialog.tsx` |
| Finder 설정 | `data/nas_config.json` |
| 런처 설정 | `data/launcher_web_config.json` |
| 터널 설정 | `data/tunnel_config.json` |
| Tunnel 도구 | `data/packages/installed/tools/cloudflare/` |

### API 라우터 등록

`backend/api.py`:
```python
from api_nas import router as nas_router
from api_launcher_web import router as launcher_web_router
from api_tunnel import router as tunnel_router

app.include_router(nas_router, tags=["nas"])
app.include_router(launcher_web_router, tags=["launcher-web"])
app.include_router(tunnel_router, tags=["tunnel"])
```

### 터널 관리 API

| 엔드포인트 | 메서드 | 설명 |
|-----------|--------|------|
| `/tunnel/config` | GET | 터널 설정 조회 |
| `/tunnel/config` | POST | 터널 설정 저장 |
| `/tunnel/start` | POST | 터널 실행 |
| `/tunnel/stop` | POST | 터널 중지 |
| `/tunnel/status` | GET | 터널 상태 확인 |

---

## 보안 고려사항

1. **별도 비밀번호**: Finder와 런처에 서로 다른 비밀번호 설정 권장
2. **강력한 비밀번호**: 외부 노출되므로 복잡한 비밀번호 사용
3. **허용 경로 제한**: 원격 Finder에서 민감한 폴더 제외
4. **Cloudflare Access**: 추가 인증 레이어가 필요한 경우 Zero Trust Access 정책 설정

---

## 문제 해결

### cloudflared 로그인 필요
```bash
cloudflared tunnel login
# 브라우저에서 Cloudflare 계정 로그인 후 도메인 선택
```

### 터널 연결 실패
1. `cloudflared tunnel run` 프로세스 확인
2. `~/.cloudflared/config.yml` 설정 확인
3. DNS 레코드 전파 대기 (몇 분 소요)

### 로그인 실패
1. 설정에서 기능 활성화 확인
2. 비밀번호 설정 확인
3. 브라우저 쿠키 삭제 후 재시도

---

*변경 이력은 `git log`와 [changelog.log](changelog.log)를 따른다.*


### 회원 앱 표면 (2026-09-14)

| 표면 | 신원 | 실행·기억의 주인 | 접속 |
|---|---|---|---|
| 원격 런처 | owner 세션 | 허브 주인 | 기존 런처 |
| 폰 네이티브 | 독립 몸 | 폰의 자아 | 기존 :app |
| 회원 대화창 | 승인된 회원 기기 | 중앙 PC의 회원별 공간 | /m/talk |
| 청탁 앱 (AI 에이전트) | 승인된 회원 기기 | 중앙 PC의 회원별 공간 | /m/ask 에서 받아 설치 |

회원 기기의 재접속 때 마지막으로 선택한 대화와 작업 상태를 복원한다. 새 대화는 이전 작업을 자동으로 이어받지 않는다. 사진 접수와 읽기 성공은 따로 표시한다. 예전 실패 기록은 답과 회상에서 제외한다.

**회원 대화창 `/m/talk`** (2026-12-10): 회원용 대화창 하나 — 대화 시작을 눌러 음성모델과 말로 대화하거나 글로 쓰고, 조회가 필요한 말만 회원 에이전트에게 맡긴다. 30초 동안 말이 없으면 대기하고, 새 대화는 새 세션이다. 주체가 회원이라 시스템 수정·주인 자료에는 길이 없다. 등록에는 비밀번호도 키 입력도 없다: 브라우저가 기기 안에서 서명 열쇠를 만들어 등록을 요청하고, 주인이 **회원 PC 관리 → 기기 등록 요청**에서 확인 번호를 견줘 허락하면 그 기기에서 바로 열린다. 이후 요청은 그 기기의 서명이 있어야 통한다. 음성 연결은 허브의 음성 설정·키를 쓴다. 홈 화면에 앱으로 설치된다(PWA — 매니페스트·서비스워커·아이콘은 `/m/talk/` 아래 공개 정적 자산, 캐시 없음). 아이폰은 설치한 앱 안에서 등록한다(Safari 와 저장소가 따로). 흐름·경계·검증 범위: `docs/EXTERNAL_SERVICE_APP_HANDOFF.md` '회원 대화창과 비밀번호 없는 기기 등록'. **음악·라디오**(2026-12-10): 회원이 "틀어 줘"라고 하면 그 대화창 페이지에서 소리가 난다. 회원 턴의 재생 봉투(`op: media`)는 허브의 `member_player` 에 맡겨지고, 대화창은 서명한 `/m/talk/state` 요청을 `wait:true`로 최대 15초 열어 둔다. 같은 기기·턴에 명령이 생기면 즉시 응답하며 한 번만 가져간다. 상태 관찰·복원은 명령을 소비하지 않는다. 페이지 안 재생기로 튼 뒤 `/m/talk/media-result` 로 실제 결과를 알린다(대화창이 닫혀 있으면 8초 뒤 '대화창이 열려 있어야' 실패). 라디오는 방송국 주소를 바로(한국 방송 HLS 는 브라우저가 못 틀 때만 hls.js), 유튜브는 허브 중계를 곡 하나짜리 열쇠 주소(`/m/talk/play/<열쇠>`)로 듣는다. 화면이 꺼지면 브라우저가 멈출 수 있다.

**청탁 앱 `indiebiz-ask`** (2026-12-24): 회원 PC에서 도는 AI 에이전트(Claude Code 등)가 일을 부탁하는 실행 파일 하나다. 사람이 대화창을 쓰듯 **같은 등록·서명·턴 경로**를 쓴다 — 허브에 에이전트용 경로·권한·어휘는 따로 없다. 회원 접속 주소의 `/m/ask` 가 그 주소로 맞춘 설치·등록 명령을 글 한 장으로 보여 주고(실행 파일은 `/m/ask/app/<기기>`), 등록은 **PC 하나에 회원 하나**다. 그 PC에 대화앱이 이미 등록되어 있으면 `indiebiz-ask join <주소>` 가 잇기 번호(6자리, 15분)를 보여 주고, 그 PC의 대화앱에서 **앱 잇기**에 번호를 넣으면 같은 회원으로 이어진다 — 주인을 다시 거치지 않고 폴더·기억·한도·관리 목록의 줄이 그대로 하나다. 그 PC에 등록된 앱이 없으면 `indiebiz-ask enroll <주소>` 가 낸 요청이 회원 PC 관리의 **기기 등록 요청**에 `AI 에이전트 앱`으로 나타나고, 나중에 연 대화앱은 등록 화면의 **이 PC에 이미 등록된 앱이 있습니다**로 번호를 받아 `indiebiz-ask link <번호>` 로 이어진다(먼저 등록된 쪽이 나중 것을 받아 준다). 등록되면 그 PC의 에이전트가 MCP 도구(`ask`·`result`·`cancel`, `indiebiz-ask mcp`)나 명령줄(`indiebiz-ask ask "…" --file …`)로 부탁하고, 답과 함께 **그 턴이 회원 폴더에 놓은 파일을 자기 PC의 `indiebiz-files/` 로 받는다**(상태 응답의 `files`). 오래 걸리면 요청 번호와 '진행 중'으로 돌아와 `result` 로 이어 받고, 되묻는 질문에는 같은 대화에서 답한다. 권한은 회원의 것이라 주인의 설정·파일·기억에는 길이 없고, 한 PC에 진행 중인 턴은 하나다 — 대화앱이 맡긴 일이 도는 동안의 부탁은 그 일이 끝난 뒤 접수된다. 에이전트가 맡긴 일은 대화앱의 지난 대화에 `[AI 에이전트의 부탁]`으로 보인다. 재생기·위치·PC 작업 폴더는 이 앱에 없다. 설계·경계·검증: [AI 에이전트의 청탁 앱](../../docs/AGENT_ASK_APP_2026_12_24.md).

회원 대화창에 더해진 것(2026-12-12~16):
- **등록 허락의 두 자리**: 데스크톱의 회원 PC 관리 외에 원격 조종실 맨 아래 **회원앱 허가 신청**(15초마다 갱신)에서도 확인 번호를 보고 허락·거절한다.
- **첨부**: 📎 아래 **사진 촬영·갤러리·파일 선택**을 나눴다. 첨부는 글로 보낼 때와 **음성 질문**에 함께 접수되고, 접수되면 입력창에서 사라진다. 진행 확인·취소에는 첨부를 보내지 않는다. 회원은 기기 서명을 거쳐 '내 파일'에서 본인 폴더의 결과를 내려받는다.
- **PC 작업 폴더**(2026-12-21) — HTTPS로 연 PC용 Chrome·Edge에서 **작업 폴더 연결 → 폴더 선택**을 누르고 읽기·쓰기를 허용한다. “하위 폴더의 장부.csv를 읽고 1월 합계를 요약.txt로 저장해 줘”처럼 글·음성으로 요청한다. 폴더 이름 버튼에서 변경·해제한다. 대화 전환·새로고침 시 다시 연결한다. 지원하지 않는 환경에서는 버튼이 숨겨지고 기존 첨부·내 파일은 그대로 쓴다.
  - 연결 중에는 목록과 요청한 파일 내용이 중앙 PC와 AI로 전달되고 기록에 남을 수 있다. 작업에 필요한 폴더만 선택한다. 브라우저의 폴더 핸들은 현재 페이지에만 있다. 일반 파일 도구·IBL·기억은 계속 허브의 회원 공간을 쓴다. 연결한 요청에만 회원 도구 `pc_folder`를 제공한다.
  - 하위 폴더 목록, UTF-8 텍스트 읽기·저장·부분 수정(128KiB), 폴더 생성, 파일 한 개 삭제를 지원한다. Excel 등은 `import`로 허브 ‘내 파일’에 사본을 보내 처리하고 `export`로 결과를 PC에 저장한다. 파일 전송·판본 확인은 20MiB까지다. 변경과 사본 전송은 건별로 확인한다. 삭제는 휴지통을 거치지 않을 수 있다.
  - 서명된 상태 요청은 해당 기기·턴·연결의 작업만 받는다. 변경 직전 요청 유효성과 원본 SHA-256을 다시 확인하고 저장 후 판본을 대조한다. 회신이 끊기면 같은 요청의 결과만 재전송한다. 120초 안에 회신을 받지 못하면 변경 여부를 PC에서 확인한다.
- **위치**: "근처 맛집 찾아줘"처럼 위치가 필요한 순간에만 그 브라우저가 기기 위치를 묻는다. 거절·측정 실패면 역·동네를 알려 검색한다.
- **음성 정정**(회원 대화창에서 시작, 12-16부터 주인 음성 표면 전부 — 원격 런처·데스크톱·폰): 실행 중인 음성 질문의 원문과 새 발화를 서버가 대조해, 명확한 대상 정정(잘못 전사된 이름 등)이면 원문의 해당 구절만 바꿔 앞 요청을 교체한다(`launcher_chat_voice.classify` 의 `replace`·`before`/`after`). 번호·단위·조회 조건은 보존하고, 반복·비교·조건 추가·모호한 말은 교체 근거가 아니다. 교체는 같은 계약이다: `/voice-state` 가 실행 중인 음성 턴에 `voice_request` 를 싣고, `/voice-intent` 의 `voice_correction` 이 그 턴 원문을 대조하며, `/messages` 의 `replace_turn_id` 가 앞 턴에 중단을 요청하고 새 턴 번호를 바로 돌려준다. 세션에는 실행 중인 턴이 하나뿐이라 고친 요청은 앞 턴이 실제로 멈춘 뒤 그 번호로 열리고, 그사이 상태는 "이전 작업을 중단하고 있습니다"다(주인 쪽 대기 기록 = `chat_session_service` 메모리, 상한 300초). [음성·글·첨부의 작업 연속성](../../docs/VOICE_TASK_CONTINUITY_REPAIR_DESIGN_2026_12_12.md)
- **스크립트와 Python**: 회원 에이전트는 공개 검토를 마친 공용 스크립트(`system_essentials/member_scripts.json` — 본문·계약 SHA-256 고정)와 회원 폴더의 `scripts/<id>.py`, 직접 쓴 Python 을 **매 호출 새로 띄우는 Linux 컨테이너**에서 돌린다(`base/member_sandbox`·`ibl/member_script`, 이미지 `scripts/build_member_python.py`). 입력으로 지정한 회원 파일만 복사하고 호스트 경로·기기 키·회원 DB 는 넘기지 않으며, 성공한 결과 파일만 회원의 새 결과 폴더로 옮긴다. 이미지·엑셀·PDF·분석 라이브러리를 갖췄다. 본체의 Docker 데몬·커널은 신뢰 경계 안이라 커널 취약점까지 완전 격리를 보장하지는 않는다. [회원 Python 실행](../../docs/MEMBER_TALK_SCRIPT.md)
- **모델·기어**: 회원 작업의 모델·기어는 회원 PC 관리에서 본체와 독립적으로 다시 정한다(2026-12-14).

회원 대화창(글·음성), 원격런처, 데스크톱과 폰의 음성 대화는 “음악을 멈춰줘”처럼 대상과 동작이 분명한 한 문장을 공통으로 분류한다. 회원은 해당 기기의 서명된 대화창 회신, 원격런처는 해당 화면의 음악 재생기, 데스크톱은 추적 중인 단일 오디오 재생기, 폰은 화면 재생기 또는 같은 재생 ID의 네이티브 스트림으로 결과를 확인한다. 확인 가능한 정지·일시정지·이어듣기·절대 음량은 실행 모델 없이 처리한다. 데스크톱 ffplay의 음량 변경이나 조건·복합 요청 등은 일반 대화로 처리한다.

회원 실행 모델이 단일 재생·정지·음량 조작에 `finish_media`를 지정한 경우 모든 공급자가 공통 실행부에서 단일 호출의 완료와 기기 성공 회신을 대조한다. API는 도구 결과 전송 후, CLI는 호출과 사용량까지 대조한 뒤 추가 추론을 생략한다. 확인이 부족한 경우에는 모델이 이어서 답한다.

일반 채팅·원격런처·회원 대화에서 Codex CLI의 한 턴이 정상 완료되고 답변과 사용량이 도착하면, 미완료 도구나 대기 티켓이 없는 경우 프로세스 정리는 별도로 진행한다. 실행 기록 `model.cli_boundary`의 `cleanup_handoff`가 그 경계다. 코딩 프로필과 중간 응답은 이 경로를 쓰지 않는다.
