# IndieBiz OS 인벤토리

## 프로젝트

이 기기의 활성 프로젝트는 런처에서 확인합니다. 현황을 갱신할 때 프로젝트 목록은 같은 디렉터리의 `projects.local.md`에 기록됩니다. 프로젝트·에이전트 변경 이벤트는 `activity.local.log`에 쌓입니다. 두 파일은 기기별 기록이며, 공유 변경 이력은 [changelog.log](changelog.log)에서 확인합니다.

## 도구 패키지 (Tools)
기본판에 든 어휘 묶음. 묶음마다의 설명은 `packages.md` 의 패키지 표에 있다.

<!-- PACKAGES_LIST:START -->
**기본 묶음 47개** — ai-ops · android · blog · books · browser-action · bulletin · business · cctv · cloudflare · community-portal · computer-use · contest · context7 · culture · data-ops · entity-lookup · family-news · finance-record · freelance-services · guest-helper · health-record · house-designer · ibl-core · investment · kosis · lecture_workspace · legal · location-services · media_producer · memory · music-player · notebook · pc-manager · photo-manager · public-files · radio · real-estate · record-ops · shopping-assistant · startup · study · system_essentials · visualization · web · web-builder · world-statistics · youtube
<!-- PACKAGES_LIST:END -->
(위 목록은 빌드가 재생성 — 손 수정 금지. 이 몸에서 켜고 끈 것과 들인 부품은 여기 적지 않는다 — 런처의 **내 어휘**나 `[self:package]{op: "list"}` 로 본다.)

## 백엔드 코어 모듈 (Extensions) - 5개
에이전트 도구가 아니라 백엔드가 직접 import 하는 코어 모듈 (`tool.json`/`handler.py` 없음)

| ID | 설명 |
|----|------|
| conversation | 대화 DB 관리 |
| gmail | Gmail 연동 |
| indienet | 외부 메신저 연동 (Nostr) |
| notification-system | 알림 시스템 |
| websocket-chat | WebSocket 채팅 |

## IBL 어휘 현황

<!-- IBL_STATS:START -->
**6노드 170 액션** — sense 39 · self 58 · limbs 13 · others 20 · engines 18 · table 22
(op 분기 액션 86개 / op 분기 패키지 33개, 나머지 op 액션은 backend-native 라우팅)
<!-- IBL_STATS:END -->
(위 수치는 빌드가 재생성 — 손 수정 금지)

이 몸이 실제로 소개·실행하는 묶음은 활성 원장 `data/vocabulary/activation.json`이 정하며, 런처 안경 메뉴 → **내 어휘**에서 깨우고 잠재운다(필수 공급자는 `data/vocabulary_policy.yaml`이 보호). 선반(`data/packages/not_installed/`)에서 들인 부품은 `data/parts/` 에 산다. → packages.md '기본판과 몸에 들인 부품'

---
*마지막 업데이트: 2026-12-05*
