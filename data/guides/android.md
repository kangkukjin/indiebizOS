# Android USB 기기 데이터 가이드

등록한 원격 폰의 화면과 앱은 [Android 제어 가이드](android_control.md)를 참고한다. 아래 내용은 USB 디버깅이 허용된 기기에 적용된다.

## 구조화 데이터: 문자·통화·연락처 (액션 없이 raw adb로)

화면 조작과 **완전히 다른 길**입니다. 문자/통화/연락처는 안드로이드 **content provider**에
구조화되어 저장돼 있어, 화면을 긁지 말고 **DB를 직접 쿼리**하면 100건이든 1000건이든
한 번에 정리·검색·집계할 수 있습니다. (메시지 "정리"가 화면긁기로 안 됐던 이유 = 도구를 잘못 골라서.)

아직 전용 IBL 액션은 없습니다. **`run_command` 도구로 adb 명령을 직접 실행**합니다.
(`run_command`는 `execute_ibl`과 같은 레벨의 최상위 쉘 도구 — IBL 경유가 아니라 곧장 호출.)
자주 쓰게 되면 `[limbs:android_message]{op}` 라는 이름으로 승격 후보 — **★아직 없는 이름입니다**(제안일 뿐이니
호출하지 마십시오). 백업 `_archive/android_full_*/`에 옛 구현 보존.

★승격 전에 물을 것: 이게 **낱말**인가 **문장**인가? 조회·정렬·집계의 *호출 순서*일 뿐이라면 답은 새 액션이
아니라 **`[self:script]` 등록 스크립트**입니다(아래 레시피가 곧 그 후보). 새 감각 표면·프로토콜·원장을
더할 때만 낱말 자격이 있습니다.

### 문자 정리 — 검증된 레시피 (2026-06-06 실측)

```bash
# ① 받은문자 조회 (정렬은 따옴표 이스케이프 필수 — 공백이 원격 셸에서 쪼개짐)
adb shell "content query --uri content://sms/inbox --projection address:date:body --sort \"date DESC\""

# ② 발신처별 집계 예: 재난문자가 몇 건인지
adb shell "content query --uri content://sms/inbox --projection _id --where \"address LIKE '%CMAS%'\""

# ③ 삭제 — 아래 함정 3개를 반드시 지킬 것
adb shell "appops set com.android.shell WRITE_SMS allow"                                   # 권한 선행
adb shell "content delete --uri content://sms --where \"address LIKE '%CMAS%'\""           # 베이스 URI
adb shell "content query --uri content://sms --projection _id --where \"address LIKE '%CMAS%'\"" | grep -c Row:  # 검증(0이어야)
```

### ★ 삭제 함정 3개 (약한 모델이 정확히 미끄러지는 곳 — 반드시 지킬 것)

1. **조용한 실패**: 권한 없이 `content delete` → **exit=0(성공)인데 0건 삭제.** 절대 exit 코드를 믿지 말 것.
   → **삭제 직후 같은 조건으로 재조회해 0건임을 확인**하기 전엔 "지웠다"고 말하지 말 것.
2. **권한 선행**: `appops set com.android.shell WRITE_SMS allow` 먼저. (Android 10+ 제약, 폰 재시작 시 초기화 → 매번 부여.)
3. **삭제는 베이스 URI**: 조회는 `content://sms/inbox` OK지만 **삭제는 `content://sms`**.
   `/inbox`에 delete 하면 `Unknown URL` 에러.

### ★★ 재난문자는 저장소가 다르다 (가장 중요)

실종경보·폭염경보 등 **재난문자(CMAS)의 진짜 원본은 `content://cellbroadcasts`** 라는 별도 저장소입니다.
`content://sms`엔 **사본(미러)** 만 있어서, **sms만 지우면 메시지 앱 화면엔 그대로 남습니다.**
앱에서 없애려면 cellbroadcasts까지 지워야 합니다.

```bash
adb shell "content query --uri content://cellbroadcasts --projection _id:body"             # 재난문자 원본 조회
adb shell "content delete --uri content://cellbroadcasts --where \"_id>0\""                 # 전체 삭제(베이스 URI)
adb shell "am force-stop com.samsung.android.messaging"                                     # 앱 캐시 재읽기 유도
```

- 삼성 메시지 앱은 자기 캐시 DB가 있어 저장소를 비워도 즉시 갱신 안 될 수 있음 → `force-stop` 후 재확인.
- 그래도 남으면 앱 내부 캐시(루트 없이 불가) → 앱 설정에서 직접 삭제하거나 화면긁기로 앱 안에서 삭제.

### 문자 저장소 조회의 한계

- **카카오톡 등 서드파티 메신저는 이 길이 없습니다.** 암호화 로컬 DB라 content provider도 API도 없음 →
  화면긁기(위 thin 액션)만 가능하고, 대량 집계·정리는 본질적으로 약합니다. **SMS만 구조화 가능.**
- 통화기록(`content://call_log/calls`)·연락처(`content://contacts`)도 같은 패턴(읽기는 READ_*, 삭제는 WRITE_* appop).

## 실측 기록 (자동 누적)
- 2026-10-24 실측: 2026-10-24 실측(삼성0): Chrome 메뉴 '설치 및 바로가기 만들기'로 PWA(WebAPK)를 설치해도 홈 화면에 아이콘이 자동으로 생기지 않았다. 앱은 앱스 화면 마지막 페이지에만 추가됐다. 홈 화면에 두려면 앱스 화면에서 아이콘을 길게 눌러 '홈 화면에 추가'를 직접 해야 했다. 설치 여부는 chrome://webapks의 설치 기록으로 확인할 수 있었다.
- 2026-10-24 실측: 2026-10-24 실측: 기기(삼성0)가 ADB가 아니라 폰에 설치된 IndieBiz 앱으로 연결된 경우, 셸 명령은 일반 앱 권한으로만 돈다. 지문 서비스 상태 조회(dumpsys)는 DUMP 권한 부족으로, 설정값 읽기는 INTERACT_ACROSS_USERS 권한 부족으로 거절됐다. 이 권한이 필요한 진단은 USB 연결 후 디버깅 허용을 받아 ADB 셸로 해야 한다.

> 실행 에이전트가 턴 종료 후 덧붙인다.
- 2026-08-20 실측: 디버그 빌드로 설치된 앱은 root 없이 `adb shell run-as <package>` 로 /data/data/<pkg>/ 내부(앱 전용 DB·파일)를 그대로 읽을 수 있다 — 릴리스 빌드면 이 경로가 막힌다.
- 2026-08-20 실측: Download/ 에 놓인 앱 백업 파일은 존재만으로 최신 데이터를 보장하지 않는다 — 실측 백업 JSON 의 entries 가 빈 배열(설치 당일 자동 생성분)이었고 사진만 그 뒤로 쌓여 있었다. 옮기기 전 백업 파일의 실제 레코드 수를 세어 볼 것.
- 2026-08-20 실측: 화면 잠금(PIN/패턴)이 걸려 있으면 ADB 는 붙어 있어도 snapshot/tap 경로가 통째로 막혀 '앱에서 복원 버튼 누르기' 같은 마지막 GUI 한 걸음을 완료할 수 없다 — 사용자에게 잠금 해제를 요청해야 한다.
