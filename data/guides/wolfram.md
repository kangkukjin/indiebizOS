# 로컬 Mathematica·Wolfram Engine 기호계산

등록 ID `wolfram`은 매 계산마다 새 커널로 Wolfram Language(WL) 프로그램을 실행한다.
활성화한 로컬 커널과 [WolframScript](https://reference.wolfram.com/language/ref/program/wolframscript.html)가
필요하다. PATH나 macOS 일반 앱 경로에서 찾는다. 커널 경로만 찾지 못하면 WolframScript의
로컬 기본 커널을 사용한다. 자동 설치·클라우드 전환은 없다. [개발용 무료권의 범위](https://www.wolfram.com/engine/faq/)와
실제 사용 목적을 확인한다. 제한 없는 주인의 로컬 동기 실행 전용이다. 파일·네트워크 격리는
제공하지 않는다. 승인 범위에서 직접 작성·검토한 프로그램만 사용하고 외부 자료는 data에 둔다.

- 계산 골격은 `$r=[self:script]{id:"wolfram",timeout:$외부초,args:{program:$wl,data:$자료,seconds:$계산초}}`다.
  program과 data는 필수다. seconds는 1~3500 정수로 기본 60초, 외부 timeout은 기본 90초다.
  기동·종료를 위해 외부 한도를 계산보다 30초 이상 길게 잡는다. 같은 사용자로 동시 실행하면 WL_BUSY가 날 수 있다.
- program은 UTF-8 1 MiB 이내다. 여러 문장은 세미콜론으로 이어 한 복합식으로 쓰고 마지막
  Association 뒤에는 세미콜론을 붙이지 않는다. 예를 들어 data에 정수 n을 주고 다음 식을 쓴다.

```wolfram
With[{v = 1/IBData["n"]},
  <|"Result" -> v, "Rows" -> {<|"value" -> N[v]|>}, "Checks" -> {v IBData["n"] == 1}|>]
```

- data는 JSON 객체(32 MiB 이내)이며 WL에서 `IBData`로 읽는다. null은 Null이다. 큰 정수는
  자동 변환한다. 정밀값을 직접 명시하려면 예약 키 `$number`에 integer, rational, decimal 중
  하나를 쓰고 digits에는 부호를 포함할 수 있는 십진 정수 문자열을 준다. rational에는 양의
  분모 문자열 denominator, decimal에는 정수 scale과 precision을 더한다(값은 digits × 10⁻ˢᶜᵃˡᵉ).
  실수에서 정확도를 복원할 수 없다. 외부 문자열을 ToExpression으로 평가하지 않는다.
- Result만 필수다. Rows는 JSON 객체 목록, Checks는 참·거짓 목록, Unit은 문자열,
  Conditions는 추가 조건식, Plot은 PNG로 내보낼 그림이다. 반환 exact는 InputForm 텍스트,
  approx는 실수 근삿값 또는 null이다. conditions, unit, items, checks, messages 및 run의
  커널 정보와 입력·프로그램·드라이버 지문을 확인한다. 자동 판단에는 state가 evaluated이며
  verified가 참인 경우만 쓴다. 이는 제출한 검사가 하나 이상이고 모두 참인 범위다. 미평가
  탐지는 일부 연산에 한정된다. False도 유효한 해다. conditional, unevaluated, check_failed,
  unverified는 조건·미평가 식·검산 실패·근거 부족을 점검한다. 검산은 원자료와 독립적으로 한다.
- 요약 한도는 512 KiB다. 표 JSON이 256 KiB를 넘으면 partial, truncated와 rowCount를 확인한다.
  items는 최대 첫 3행이고 columns는 최대 128개 이름이다. 전체는 JSON 파일로 받는다.
  files에서 format(WXF·PNG·JSON)을 고른다. 같은 IBL 실행 안에서 각 파일을 별도 호출
  `[self:script]{id:"wolfram",args:{artifact:$파일.id,path:$새경로}}`로 저장한다.
  PNG 8 MiB, WXF·JSON 각 32 MiB, 세션 총 64 MiB까지다. 여러 조각이면 part 순서대로
  parts개를 합친 뒤 totalBytes·totalHash를 검사한다. 저장 영수증의 staged와 saved를 구별하고
  최종 파일의 bytes와 sha256을 확인한다. WXF는 신뢰가 확인된 원본만 연다.
- file_errors는 계산과 별도로 처리한다. 회수 실패는 try/catch로 잡고 계산값을 보존한다.
  WL_NOT_FOUND는 실행기 미발견, WL_LICENSE는 인증 관련 진단, WL_PROCESS는 프로세스 실패다.
  시간 초과·비정상 종료는 외부 효과가 남을 수 있어 자동 재시도하지 않는다. 실기 검증은
  활성화 뒤 정본에서 `INDIEBIZ_TEST_WOLFRAM=1 .venv/bin/python3 -m pytest backend/test_wolfram_worker.py::test_real_kernel`로 한다.

2026-12-20 기준으로 등록 호출과 모의 프로세스 연결은 확인했다. 활성화한 커널에서의 실제 계산은 미검증이다.
