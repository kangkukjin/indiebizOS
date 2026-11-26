# Playwright 세션과 조작 결과 확인

확인창·이동 대기, 드래그 검증, 네트워크 오류 또는 다운로드 영수증을 해석할 때 필요한 절을 읽는다.

## 작업별 Playwright 세션·확인창·이동 대기

Playwright 세션은 주체·프로젝트·에이전트·작업별로 격리된다. 작업 ID가 없는 직접
IBL 실행은 실행마다 새 세션이다. 여러 HTTP 호출을 한 작업으로 잇는 호출자는 같은
`task_id`를 요청 봉투에 보낸다. 서로 독립인 작업에는 다른 ID를 쓴다. 같은 작업의
여러 탭은 순서대로 전환하며, 병렬로 하나의 활성 탭을 조작하지 않는다.
`session_owner`·`tab_id`가 결과에 실리고 다른 세션의 탭 ID는 전환할 수 없다.
새 세션은 공용 자동 쿠키 파일을 읽거나 덮지 않는다. 로그인 재사용은 기존
`cookies save/load`로 명시한다. 180초 유휴 종료 뒤에는 다시 navigate해야 한다.
Chrome MCP는 사용자의 공유 브라우저이며 이 격리·dialog·wait 옵션을 지원하지 않는다.

```ibl
[limbs:browser]{op:"navigate",url:"https://example.com",driver:"playwright",wait:"load"}
[limbs:browser]{op:"click",ref:"관측한_ref",driver:"playwright",dialog:"accept"}
[limbs:browser]{op:"press_key",key:"Enter",driver:"playwright",dialog:"accept",dialog_text:"응답"}
```

`dialog`는 **그 조작 한 번에만** 적용된다. 기본은 dismiss이며 confirm/prompt를
자동 취소하면 `DIALOG_NOT_ACCEPTED` 실패와 `dialogs`·`dialog_dismissed`를 반환한다.
명시적 dismiss도 취소 사실을 반환한다. 실제 업무 성공은 변경된 화면에서 다시 확인한다.
`dialog_info`는 마지막 기록을 읽으며 이미 닫힌 확인창을 뒤늦게 승인하는 명령이 아니다.

navigate의 `wait_for`는 goto 완료 조건(domcontentloaded/load/networkidle), `wait`는
그 뒤의 대기다. `stable`(기본)은 기존 동적 안정화, `load`는 추가 대기 생략,
`idle`은 networkidle까지 기다리되 시간 초과는 실패다. 정적 화면에는 load를 쓰고
동적 화면은 stable 또는 후속 wait(selector/text)로 확인한다. `session_started:true`는
이번 이동에 브라우저 기동이 포함됐다는 뜻이다.
iframe list와 switch의 index는 메인 프레임을 제외한 0부터의 같은 목록이다.
name/id는 정확 일치, url은 부분 일치이며 메인으로 복귀할 때는 mode:reset을 쓴다.


DOM 동의·약관 버튼은 자동 클릭하지 않는다. snapshot으로 내용을 읽고 필요한 버튼을
명시적으로 click한다. 클릭 성공은 도구 조작의 완료이며 업무 성공은 완료 화면·산출물로 확인한다.
iframe switch 뒤 snapshot도 그 프레임만 읽으며 `frame:{kind,name,url}`을 반환한다.
프레임은 명시적인 reset 또는 navigate(goto/back/forward)까지 유지된다. navigate는
실패하더라도 메인 프레임으로 복귀한다. 여러 호출에 걸쳐 switch→snapshot→check를
이어 쓸 수 있으며, 실패 후 새 페이지로 이동할 때 이전 프레임 문맥이 남지 않는다.

탭 전환은 `tab list`의 `tab_id`를 사용한다. `mode:"switch", index:0`은 현재 목록의 첫 탭이다. 오래 유지하는 연결에는 위치보다 tab_id를 사용한다.


## 드래그와 조작 결과 확인

`[limbs:browser]{op:"drag", source_ref:"e1", target_ref:"e2", driver:"playwright"}`는
snapshot의 이름·역할을 영수증 `source`·`target`에 남긴다. 놓는 자리는 화면 안의 작은 요소나
칸 제목을 권장한다. 긴 영역은 보이는 부분에서 실제로 닿는 점을 고르고, 두 대상을 한 화면에
놓을 수 없거나 가려졌으면 `DRAG_NOT_IN_VIEW`로 조작 전에 거절한다. 누른 뒤 스크롤·시작 대상
변경은 `DRAG_TARGET_UNVERIFIED`와 관측으로 반환한다. 성공도 `verification:gesture_only`이며
서버 저장 성공의 증거는 아니다. 화면과 새로 읽은 저장 결과를 대조하고 실패한 항목을 보존한다.
Chrome 드라이버는 두 ref의 드래그 좌표 연결을 지원하지 않아 명시 오류를 반환한다.

## 네트워크 기록

Playwright는 세션 시작부터 각 탭의 HTTP 응답과 응답 없는 요청 실패를 수집한다.
`[limbs:browser]{op:"logs", mode:"network"}`로 조회한다. `status:409` 같은 HTTP 오류와
`status:null`·`failure`가 있는 연결 실패를 구분한다. 요청/응답 본문·헤더는 수집하지 않는다.
기록은 세션의 최근 500건 중 기본 50건을 반환한다(`capacity`, `retained_count`, `count`).
진행 중 요청은 아직 없을 수 있으며 이 목록만으로 전체 요청 성공을 단정하지 않는다.
`capturing:false`는 빈 성공이 아니라 `NETWORK_CAPTURE_INACTIVE` 실패다. 새 세션은 새로 수집한다.


## 조작 중 브라우저 사건과 다운로드 (Playwright)

click·press_key·evaluate 등은 같은 사건 수집기를 쓴다. 관측된 사건만 `opened_tabs`,
`closed_tabs`, `navigated`(이전/새 URL, 관측된 문서 status_code), `downloads`,
`file_chooser`, `page_errors`에 담고 활성 변경은 `active_tab_changed`로 알린다.
`page_errors`는 `logs mode:"console"`에도 `source:"pageerror"`로 남는다.
`file_chooser`가 보이면 snapshot으로 파일 입력을 찾아 `upload_file`에 ref/selector와 path를 준다.
파일 선택창을 열었다고 업로드가 완료된 것은 아니다.

영수증은 그때까지 **관측한** 사실이다(`event_scope:"pending_and_during_operation"`).
클릭·입력 등의 반환 전 짧은 사건 전달 유예(80ms)가 있으며 페이지 안정화나 인과관계를 보장하지 않는다.
더 늦은 사건은 다음 조작/조회 영수증에 남고, 필요한 화면 조건은 `wait`로 기다린다.
보류 사건은 최근 256건이며 초과량은 `events_omitted`로 알린다.
입력 중 탭이 닫혀 키 해제를 끝내지 못하면 `verification:"page_closed_during_input"`,
`input_completed:false`로 닫힘 관측을 돌려준다. 남은 탭에서 결과를 확인한다.

```ibl
$받음 = [limbs:browser]{op:"click", selector:"a[download]", path:"outputs/export.bin", driver:"playwright"}
return $받음.downloads
```

click·press_key·evaluate·type의 `path`는 내려받기 저장 위치로 쓸 수 있다. 생략하면
`outputs/browser_downloads/<고유번호>/<서버 파일명>`에 저장한다. 같은 조작에서 여러 파일이면
명시 경로의 두 번째 파일부터 `_2`, `_3`를 붙인다. 텍스트·이진·Blob 파일 모두 브라우저가 받은
바이트를 저장하며, 서버 파일명은 기본 경로의 파일명 부분으로만 사용한다.
`downloads`의 `saved:true`·`path`·`size`가 저장 영수증이다. 저장 완료는 최대 30초 기다리며
실패는 `DOWNLOAD_NOT_SAVED`와 파일별 오류로 반환한다. 늦게 시작된 내려받기는 다음 영수증에
실리고, 조작의 path 지정이 끝난 뒤 시작됐다면 기본 위치에 저장한다.
세션을 닫아도 저장된 파일은 남는다. 파일의 업무 내용은 필요에 따라 재독·대조한다.

IBL에서 다운로드 일부 실패를 catch했다면 `$error.details.tool_result.downloads`에 원 영수증이 남는다.
`saved:true`인 파일은 같은 결과에서 확인하고, 실패 원인도 각 항목에서 읽는다. 영수증 확인을 위해
클릭·다운로드를 다시 실행하지 않는다. 이는 실제 페이지의 업무 완료나 파일 내용 품질을 보증하지 않는다.

네트워크는 컨텍스트에서 수집하므로 새 탭의 첫 요청도 포함한다. 내려받기 HTTP 응답이
브라우저에서 노출되지 않는 경우 상태코드를 만들어내지 않는다(`coverage_limits`).
`logs mode:"network"`의 `download_history`는 최근 100건의 저장 결과를 별도로 제공한다.
파일 전환 때 문서 요청이 `net::ERR_ABORTED`로 끝날 수 있으므로 같은 URL의 저장 영수증과
함께 해석한다. Blob 내려받기에는 HTTP 요청 자체가 없다.

슬라이더는 `type` 대상이 아니다. snapshot의 `value`, `min`, `max`, `step`을 읽고 click으로
초점을 준 뒤 `press_key`의 Home/End·ArrowRight/ArrowLeft로 조절하고 값을 다시 읽는다.
HTML range는 min/max/step(생략 시 0/100/1)을 표시한다. 사용자 정의 ARIA slider는
공개한 min/max만 표시할 수 있으며 step을 추정하지 않는다.
