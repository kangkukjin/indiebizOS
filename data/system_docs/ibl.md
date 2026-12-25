# IBL — 언어와 실행 계약

IBL의 현재 문법은 명시 값·함수·반복·실패를 한 구조로 다룬다.
작성 교재는 [IBL 조합](../guides/ibl_composition.md)(도구 결합·문서 읽기·재개는 [둘째 권](../guides/ibl_composition_tools.md), 같은 글자·같은 기록·그룹 대표는 [셋째 권](../guides/ibl_composition_keys.md)), 상시 문법은
[실행기 교재](../common_prompts/fragments/12_ibl_only.md)다. 별도의 신판 소개를 읽어 문법을 선택하지 않는다.
모델 도구의 새 코드는 판본 2로 작성한다. 실행·검수·활성 저장은 판본 2만 허용한다.
외부 원문에는 `edition:2` 또는 `#!ibl edition=2`가 필요하며 무표기는 `EDITION_REQUIRED`,
지원 밖 형식은 `EDITION_UNSUPPORTED`로 효과 발생 전에 거절한다. 실행 경로는 현행 컴파일러 하나다.

등록 PC·폰으로 보내는 `op:ibl`의 `code` 문자열은 그 기기에서 실행할 별도 프로그램이다.
허브는 전송 전에 판본을 고정한다. 헤더를 생략하면 현재 판본을 붙이고, 지원하지 않는 판본은
전송 전에 거절한다. 외부 원문을 실행기에 직접 제출할 때는 위의 판본 명시 규칙을 따른다. [원격폰 결과·파일 왕복](../guides/remote_phone.md),
[원격 PC 인용·검증](../../docs/REMOTE_PC_SETUP_VERIFICATION.md)을 따른다.

등록 PC에서 IBL을 실행하려면 사용자 세션 헬퍼가 그 PC의 IndieBiz OS 능력을 신고해야 한다. 허브는 판본이 있는 문장을 로컬 엔진에 한 번 전달한다. `no_indiebiz_body` 응답을 받으면 해당 PC의 IndieBiz OS가 실행 중인지 확인한다. [원격 PC 실행](../guides/remote_pc_execution.md)

## 조합 연산자

<!-- GRAMMAR_OPERATORS:START -->
| 연산자 | 이름 | 의미 |
|--------|------|------|
| `>>` | Sequential | 성공한 값을 선언된 다음 인자에 전달. 빈 목록도 정상 값 |
| `&` | Parallel | 실행(낱말·함수 호출)을 나란히 돌리고 가지 순서의 목록을 반환. 돌릴 것이 없는 값끼리는 거절 — 값의 묶음은 `[a, b]`(2026-12-24 개정). 자동 펼침 없음 |
| `??` | Fallback | 잡을 수 있는 실패만 대체. 0건·빈 문자열·null은 그대로 반환. 왼쪽 호출이 덜 받은 값을 싣고 실패하면 대체하지 않고 그 받은 값을 반환(불완전 표지는 남음) |
| `;` | Statement (독립 문장) | 독립 문장 경계(줄바꿈과 동일). 실패 즉시 중단, 계속할 곳은 try/catch로 명시 |
<!-- GRAMMAR_OPERATORS:END -->

- **`&`의 가지는 실행이다(2026-12-24 언어 개정)**: 가지에 낱말·함수·명사 호출이 하나도 없는 `&`는 구문에서 거절한다(`$a & $b`, `[1] & [2]`, `1 & 3`, `set(a) & set(b)`). 이미 받은 값의 묶음은 목록 `[$a, $b]`가 같은 값이다 — `[$a, $b] >> [table:join]{on:"id"}`. 값과 실행이 섞인 `$a & [sense:x]{…}`는 그대로 받는다. 값끼리의 `&`는 파이썬에서 뜻이 따로 있어(둘 다 참·비트·집합의 겹침) 말없이 다른 값이 됐고, 꼴을 하나씩 골라 막던 규칙은 새 꼴마다 샜다. 정본=`docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md` 19절.

- **노드 지정 `[node:action]{…}@별칭`**(2026-10-05): 그 도구 호출을 어느 몸에서 실행할지 — `@hub`=주 컴퓨트 노드(PC), `@폰2` 등 등록된 기기 별칭. 인자 블록 밖, 호출 직후에만 쓰며 함수 호출·each 블록에는 붙일 수 없다(`TARGET_NODE`). 라우팅은 엔진의 다중 노드 분산(`_resolve_and_maybe_forward`)이 맡고, 지정은 호출 신원(영수증 재사용·재개)에 포함된다.

## 작성과 검사

```ibl
#!ibl edition=2
[def:가중점수]($목록, $배수=2) {
  $목록 >> [table:each] {
    return {id:$it.id, weighted:$it.score * $배수}
  }
}
$목록 = [{id:"007",score:7},{id:"b",score:5}]
$결과 = $목록 >> [fn:가중점수]{배수:3}
return $결과
```

`check:true`는 같은 컴파일러로 효과 없이 검사한다. 결과는 `valid`(검사한 범위에서 적합),
`invalid`(확정 오류), `incomplete`(미확정 타입의 실행 시 검사 필요), `failed`(검사 기반 오류)다.
`ok`는 업무 품질·모델 정확성·전건 완료를 보장하지 않는다. 진단의 `location`은 제출 원문 또는
저장 함수 안의 위치이며, `call_path`는 함수 호출 경로다. 기존 `source_span`은 연결 원문의 위치를 유지한다.
`issues`의 확정 오류를 모아 고친 뒤 전체를 재검사하고, `warnings`는 의도에 비춰 검토한다.
`warnings.HUMAN_CONFIRM`은 선언된 사람 승인 대상의 사전 안내다. `facts.requirement`는 연산이 정해진 `declared` 또는 동적 연산의 `possible`; `conditional`·`visits_upper_bound`는 조건부 호출·방문 상한이며 실제 승인 횟수가 아니다. check는 승인·대상 조회를 하지 않는다. 실행이 suspended이면 승인 후 같은 code·inputs와 resume으로 이어간다.
`warnings`의 `UNOBSERVED_FIELD`는 fixture·실사용에서 관측된 반환 필드(`data/ibl_return_shapes.json`) 밖의 이름을 읽는다는 뜻이다. 선언이 아니라 흔적과의 불일치이므로 오류가 아니며, `describe`나 작은 실행으로 실제 필드를 확인한다.
`preflight`는 선언된 AI 방문 상한과 미상을 구분한다. `source_hash`는 제출 원문, `plan_hash`는 의존 계획의 지문이다.
검사·실행은 같은 컴파일러를 사용하며 검사 결과를 실행 승인 토큰으로 쓰지 않는다.
액션 인자는 해당 액션의 선언으로 검사한다. `target`은 공용 기기 지정 인자가 아니며,
실제로 읽는 액션의 스키마·params·별칭에 선언된 경우에만 받는다. 미선언 인자는
`UNKNOWN_ARGUMENT`로 거절한다. `@별칭`의 몸 주소 지정과 등록 손발을 호출하는
`[limbs:guestpc]{limb:...}`는 별도의 실행 경로이며 업무 인자 `target`과 혼동하지 않는다.
통과 응답의 `execute_args`는 검사한 원문과 `inputs`·`budget`·`edition`·`value_protocols`를
보관한 `$checked:` 참조다. 그대로 호출하면 다시 작성하지 않고 실행하며, 명시한 인자는
해당 인자 전체를 교체한다. 입력의 `$ref`는 출처 참조로 보존하고 실행 시 다시 검증한다.
마스킹된 원문·입력에는 실행 손잡이를 주지 않는다. 기존 코드만 보관한 참조도 계속 읽는다.
검사 대응표·범위: [작성 지원 첫 구현](../../docs/IBL_AUTHORING_SUPPORT_IMPLEMENTATION_2026_09_24.md).
함수와 라이브러리의 자유 변수는 오류다. 인자를 명시하며 첫 인자가 파이프 자리다.
파이프 입력과 같은 인자를 동시에 쓰면 null·빈 목록이어도 충돌이다. 재귀는 지원하지 않는다.
같은 범위의 앞으로 나온 함수도 부를 수 있고 지역 함수가 등록 함수보다 우선한다.
`check.functions`와 함수 `describe`의 계약은 같은 컴파일러가 만든다. 입력·반환·필수 인자 외에
`pipe_input`·`default_expressions`·`effects`·`actions`·`source_hash`를 제공한다.
효과와 도구 목록은 함수별 전이적 가능 범위이며, 다른 함수의 효과를 섞지 않는다.
실행 시 타입 검사 수는 `guards_total`로 전달한다. 성공·실패 `check`의 정보 진단은 `runtime_checks`에 요약하며, 전체 위치·호출 경로는 `guards_ref.read_args`를 `read_result`로 조회한다. 확정 오류는 계속 본문에 표시한다.

## 값·식

변수는 값 그 자체다. 데이터의 `error`, `success`, `items`는 일반 키다.
목록은 0/1/N건 모두 목록이며 `.items` 같은 가상 필드는 없다. 길이는 `len($x)`다.
행 목록을 받는 자리(filter·sort·take·select·compute 의 items, `table:each`)는 `items` 행 목록을 가진 Record 봉투도 그대로 받는다(2026-09-30 개정 — 통화는 `{items:[…]}` 하나다. join·groupby·dedup·judge 의 결과나 JSON 배열을 읽은 `.data`를 `.items` 없이 이어 쓴다). `items` 목록이 없는 Record 는 받지 않는다. `[table:sort]`의 `by`는 필드 이름 또는 목록(다단계, 앞의 키가 먼저)이다. `[table:join]`은 `right`를 명시하면 파이프 값이 `left`다.
분기 결과가 목록 또는 `items` 봉투여도 각 갈래를 같은 행 타입으로 해석한다. 비목록 갈래는
`each`를 포함해 실행 전 오류이며, 미확정 값은 실행 시 검사한다. 등록 부품의 반환이 단순
`Record`로만 선언되면 행 목록을 보장하지 않으므로 실제 `items` 필드를 계약에 선언한다.
레코드와 목록은 불변이고 변수만 재바인딩한다. 외부 입력은 `inputs`로 명시하며 이전 턴 변수는 자동 주입하지 않는다.
큰 본문은 `[self:read]{path:...}`의 `.text`를 전달한다. 일반 외부 값은 `inputs`로 받는다.
`files`, `files_from`는 실행 인자로 받지 않는다. 외부 값은 `inputs`로 전달한다. 현재 실행은 반환된 `resume:{run_id}`와 동일한 code·inputs로 이어간다.
고친 프로그램은 `reuse:{run_id}`로 이전 실행에서 액션·인자·해소된 계약·구현·의존성과 실행 의미가 같은 읽기 호출(`read_external`)의 영수증을 재사용한다. 쓰기·인자가 바뀐 호출은 다시 실행하며, `model_reuse` 선언이 있는 모델 성공 결과도 설정이 같으면 재사용한다. `reuse:{run_id,models:false}`로 새 판단을 요청한다. 현재 실행의 쓰기 자원과 겹치는 읽기는 과거 영수증을 사용하지 않는다(자원 미상은 전체 제외). 재사용은 `receipt_reused` 증거와 `reuse` 봉투에 남는다. 파일 읽기 영수증은 수정 시각·크기·SHA-256을 싣고 읽기 전후 변경을 검사하며, 같은 경로의 파일이 바뀌었으면 빌리지 않고 새로 읽는다(`reuse.skipped` 사유 `resource_changed`, 지문 없는 옛 영수증은 `freshness_unknown` — 2026-10-07 긴문장 33회차 L33-2). 미복원 호출은 `reuse.skipped`에 위치·사유·후보별 변경 지문 차원을 기록한다(호출 20개·후보 5개와 전체 수, 옛 영수증의 비교 자료 부재는 명시). inputs 값 자리의 `{"$ref": result_ref.id, "path": [...]}`는 저장된 결과를 복사 없이 넘긴다(path 생략 = 최종 값).
참조 입력은 값과 함께 원 결과의 지문·참조·선택 경로·원천 불완전성을 `input_ref` 근거로 전달한다.
필드 선택·순수 변환·함수 호출 뒤에도 근거가 이어지며 `evidence($입력)`에서 원 결과로 돌아갈 수 있다.
입력 값 안의 업무용 `error`·`source_complete` 키는 상태로 해석하지 않는다. 같은 값이라도
참조 출처가 바뀌면 동일 실행의 `resume`으로 취급하지 않는다.
결과 저장 ID는 표시 본문과 마스킹 경로를 함께 묶은 불변 기록의 해시다. 두 정보가 검증된
저장본만 입력으로 연결하고, 가려진 경로와 겹치는 선택은 거절한다. 변형 기록이 없는 옛
저장본·손상본·저장 도중의 본문은 열람할 수 있지만 입력 값으로 재사용하지 않는다.
판본 2 Text는 JSON처럼 생겼어도 문자열이며, read_result와 입력 참조가 같은 타입을 따른다.
마스킹된 결과는 가리지 않은 필드·행을 명시 path로 선택해 재사용한다. 손실 없는 wire의
선택값과 그 경로를 해소하는 태그·레코드 키를 함께 검사하므로 다른 형제값의 마스킹은
독립 필드를 막지 않으며, 가린 값·구조는 계속 거절한다. 전체값이 필요하면 원천 조회와
가공을 같은 프로그램에 두고 기존 성공 읽기를 `reuse`로 잇는다.

일반 문자열은 문자 그대로다. f 문자열만 보간하며(`f"{$row.id}"`, `f"${1+2}"`) 한 번만 해석한다.
`${…}` 안은 식이다. 그 안의 문자열은 바깥과 같은 따옴표를 그대로 쓴다(`f"${get($r,"url","")}"`, 중첩 f 문자열 포함 — 2026-12-05 개정,
렉서가 `${`와 `}`의 짝과 안쪽 문자열을 세어 바깥 문자열의 끝을 찾는다). 보간식 안의 따옴표는 이스케이프(`\"`)하지 않으며 쓰면 구문 오류다.
보간은 Text·Number·Bool 및 이들로만 구성된 조건부 값을 받는다. 구조는 `json($x)`, 결측은 `has($r,"key")`와
`get($r,"key",기본값)`을 사용한다(기본값을 생략하면 null — 2026-09-30 개정). null은 존재하는 값이다. `"007"`을 복사하면 문자열이 유지된다.
산술·동등·순서의 숫자 관측 정책은 기존 `common/value_semantics.py`를 공유한다.

### 식은 파이썬처럼 쓴다 (2026-12-23)

계산하는 말(식·기본 함수)은 파이썬 것을 통째로 받는다. 세계를 다루는 말(명사·출처·미확인·재개·병렬·권한)은 IBL 이 키운다
(언어 개정, 사용자 승인. 정본 설계 [파이썬 식](../../docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md)).
**파이썬과 같은 값이 나오거나, 이유를 말하며 거절한다. 말없이 다른 값을 내지 않는다.** 예외는 아래 표가 전부이며,
`backend/test_ibl_python_notation.py`가 같은 식을 진짜 파이썬과 함께 계산해 지킨다. 새로 받는 표기는 그 시험에 먼저 더한다.
기본 형마다 흔한 조립 꼴 389개는 `backend/test_ibl_python_idioms.py`가 넷으로 나눠 지킨다: 같은 값 / 대신 쓸 꼴을 말하는 거절 / 아래 표의 다른 값 / 대신할 것이 없는 거절. 어디에도 들지 않으면 실패한다.
거절문이 댄 꼴은 그 시험의 `WAYS`가 실제로 돌려 파이썬의 값과 견주고, 실제 턴에서 거절되던 꼴은 `FROM_TURNS`가 지킨다. 식 모듈과 실행 전 검사의 안내 문장 가운데 쓸 꼴을 보여 주는 것은
`backend/test_ibl_hint_forms_stand.py`가 소스에서 전부 모아, 문장마다 그 꼴이 서는지 돌려 본다(문장을 고치거나 새로 쓰면 표와 어긋나 실패한다).

- **표기**: 목록·레코드 표기와 괄호 속 생성식(여러 겹 `for`·`if`), 풀어 받기, `+=` 류, `A if c else B`, 연쇄 비교(괄호를 친 비교는 잇지 않는다), `not in`·`is None`,
  `lambda`, `f"{$x:서식}"`, `[*$a]`, `"-"*40`·`[0]*3`·`$목록 * 3`(변수에 든 글자는 곱하지 않는다), `1_000`·`0x10`·`r"…"`, `( )`·`[ ]`·레코드 안의 줄바꿈, `for`·`while`·`if/elif/else {…}`.
- **함수·메서드**: `str int float range reversed list dict`, `sorted(key=,reverse=)`·`min/max(key=)`·`enumerate(start=)`·`sum(start=)`, 글·목록·레코드의 흔한 메서드
  (정본 목록 = `backend/common/expression_methods.py`의 `CONTRACTS`). `$r.이름(…)`에서 그 칸에 함수가 들어 있으면 메서드보다 그 함수가 먼저다.
- **구현 경계**: `expression_python.py`가 모두 기존 노드로 푼다. 검사기·실행기·영수증·재개는 새 표기를 모른다. `for`·`while`은 `[repeat:]`다.
  본문의 `$i`는 바깥 값이며, `[repeat:]`의 차례 번호와 섞이지 않는다. 반복 안에서 처음 만든 이름은 반복 뒤에 보이지 않는다(거절).
- **계산 모음**(2단계): `statistics` `collections` `itertools` `math` `re` `datetime`을 import 없이 모듈 이름째 부른다. 계산은 파이썬 표준 라이브러리가 하고
  `expression_modules.py`는 값만 옮긴다. 부를 수 있는 이름은 그 파일의 `CONTRACTS`뿐이며, 없는 이름은 되는 것을 말하며 거절한다. `backend/test_ibl_python_modules.py`가 이름마다 파이썬과 견준다.
  시계·난수는 읽지 않는다(`now`·`today`·`random` 거절, 오늘은 인자로 받는다). 차례로 내는 것(`pairwise`·`groupby` …)은 목록, 묶음은 목록, `Counter`는 레코드(셀 값은 글자), `re.search` 결과는 `find_all`과 같은 행이나 null이다.
  날짜와 시각은 ISO 글자이므로 빼기와 `.year` 대신 `date_diff`·`date_add`와 자르기를 쓴다. 모듈 이름은 `$` 없는 반복 변수 이름으로 쓸 수 없다.
- **순서**(2026-12-23 개정, 사용자 승인): 수·글자·시각에 더해 **묶음(목록)은 앞자리부터**(파이썬의 튜플·목록 비교와 같은 값), **사물은 종류·식별자 순**으로 견준다.
  그래서 `sorted($행, key=lambda r: [r.a, r.b])`, `min/max(key=)`, `<`, `itertools.groupby(sorted($행, key=f), key=f)`가 묶음과 사물에 그대로 선다. 파이썬에서 튜플이 맡던 일을 목록이 맡는다.
  같은 자리의 두 값이 서로 견줄 수 없으면(수와 글자, null, 참거짓, 레코드) 거절하고, 사물은 사물끼리만 견준다(이름순은 `.label`을 키로). 표시 이름은 같음과 마찬가지로 순서에도 들지 않는다.
  **레코드의 키는 글자뿐이다.** 사물·묶음·숫자를 키로 쓰면 대신 쓸 꼴(묶어서 행 목록으로, 숫자는 `str`)을 말하며 거절한다. 사물로 찾는 일은 명사의 역할 자리가 맡는다. 키 없는 `min`·`max`도 글자·묶음·사물을 같은 차례로 고른다(`sorted(…)[0]`·`[-1]`과 같은 값. 같으면 먼저 나온 것).
  정본 = `common/value_semantics.py`의 `compare_order` 한 곳(식·조건·열 이름 정렬이 같이 쓴다). 열 이름 정렬(`sorted($행,"열")`·`[table:sort]`)도 사물과, 묶음만 든 열을 같은 차례로 놓는다(글자와 섞인 열은 종전의 글자 꼴 순서 — 열 정렬은 실패하지 않는다). 시험 = `backend/test_ibl_order_of_lists_and_things.py`.
- `$` 없는 이름은 목록 표기·lambda·for가 만든 것만 읽는다. `$i`·`$it`·`$error`는 그 이름을 만드는 블록 안에서만 읽기 전용이다.
- 옛 판본(edition 1)의 식은 바뀌지 않는다.

| 파이썬 | 여기서는 |
| --- | --- |
| 빈 값을 거짓으로: `if $목록`, `$x or 기본` | 거절. `len($목록) == 0`, `$x == null`, null이면 쓸 기본값은 `coalesce($x, 기본)`(null이 아닌 첫 값 — 빈 글자·0·빈 목록은 값이다), 레코드의 없는 키는 `get($r,"키",기본)` |
| 목록 표기·lambda 안의 도구 호출 | 순수 식만. 항목마다 도구를 부르면 `[table:each]` |
| `append`·`sort`·`$a[0] = 1` | 거절. 값은 바뀌지 않는다: `$a += [1]`, `sorted($a)`, `{**$r, 키:값}` |
| set·tuple·class·import·def·try·print·break | 거절. 대신 쓸 꼴을 거절문이 말한다 |
| 튜플 키 `key=lambda r: (r.a, r.b)`, 튜플·객체가 키인 `dict` | 묶음 키 `[r.a, r.b]`는 같은 값. 레코드 키는 글자뿐이라 묶어서 행 목록으로 둔다 |
| `True > False`, `[1, True] < [1, False]` | 거절. 참거짓에는 순서가 없다 |
| `"1" == 1` 거짓, `"3" * 2` = "33" | 참, 6 — 수집한 숫자는 글자로 온다 |
| `0.1 + 0.2`, `round(2.675, 2)` | 십진수로 계산한다: 0.3, 2.68 |
| 글자로 바꾼 `4/2`·`True`: "2.0"·"True" | "2"·"true" |
| `sorted(["b","a","B"])` = B a b, `"Z" < "a"` 참 | a b B, 거짓 — 글자의 순서는 대소문자를 가리지 않는다 |
| `True == 1` 참, `True + 1`, `sum([True, False])`, `isinstance(True, (int, float))` 참 | 거짓, 거절, 거절, 거짓 — 참거짓은 수가 아니다. 개수는 `len([x for x in $목록 if 조건])` |
| `isinstance($x, int)`, `isinstance($x, float)`, `type($x) == dict` | 거절. 숫자는 한 종류라 `isinstance($x, (int, float))`로 묻는다. 종류 이름은 `dict`·`list`·`str`·`bool`·`(int, float)`뿐이고 여럿은 `(list, dict)`로 묶는다. null은 `$x == null`, 사물·명사값은 어느 종류에도 들지 않는다 |
| `5 & 3`(비트), `(a > 1) & (b < 2)`, `set(a) & set(b)`, `$a.keys() & $b.keys()`, `a \| b`, `^`, `<<`, `~` | 비트 연산은 없다. `&`는 실행(낱말·함수 호출)을 나란히 돌려 결과를 목록으로 묶는 병렬이고 `>>`는 파이프다. **가지에 실행이 하나도 없는 `&`는 구문에서 거절한다(2026-12-24 언어 개정)** — 값끼리의 `&`는 파이썬에서 뜻이 따로 있어(둘 다 참·비트·집합의 겹침) 말없이 다른 값이 됐고, 그 꼴을 하나씩 골라 막던 규칙(수·참거짓 12-23, 집합·키 묶음 12-23 밤)은 새 꼴마다 샜다. 값의 묶음은 `[a, b]`가 같은 값이다: `[$a, $b] >> [table:join]{…}`. 값과 실행이 섞인 `$a & [sense:x]{…}`는 그대로다. 거절문은 `[a, b]`, `and`, `intersection(a, b)`를 대고, 그 밖에는 `or`, `union`, `{**$a, **$b}`, 정규식 플래그 `re.M + re.S`를 쓴다 |
| 같은 키가 두 번 나오는 레코드 표기(뒤의 값이 덮음) | 거절. `unique`·`collections.Counter`·`itertools.groupby`를 안내한다 |
| `$b = $a; $a += [1]` 뒤의 `$b`, lambda 속 바깥 값 | 그때의 값 그대로 |
| `{k: 1}`의 k는 값 | 글자. 값이면 `{$k: 1}` |
| `f"{x}"`, `f"{{"` | `$` 없는 중괄호는 글자다. 목록 표기·lambda·for가 만든 이름은 보간한다 |

`{{`는 파이썬 보간 `{$…}`를 함께 쓴 문자열에서만 중괄호 한 글자가 된다. 쓰지 않은 문자열의 뜻은 그대로다.

객체·목록·조건·인자·콜백에서 같은 식을 사용한다.
`&`·`>>`·`??`·`?`로 시작하는 줄은 앞 식의 계속이다 — 여러 줄 병렬·파이프를 줄 머리 연산자로 잇는다(2026-09-26 개정, `?`는 2026-09-29). 산술 연산자는 앞줄 끝에 두며, 새 문장 줄 첫 산술 연산자는 SYNTAX로 거절한다. 독립된 부호 값은 `return -2` 또는 `; -2`로 명시한다. `}`로 끝나는 제어 블록 문장(`[if:]`·`[case:]`·`[repeat:]`·`[try]`·`[def:]`) 뒤에는 구분자 없이 같은 줄에 다음 문장을 쓸 수 있다(2026-09-30 개정). `($r) => $r.score * $factor`는 생성 시점의 값을 캡처한다.
객체 필드·목록 원소·호출 인자는 함수·도구 호출과 `>>`·`&`·`??` 조합을 받는다.
필드·원소는 원문 순서로 평가하며 인자를 완성한 뒤 바깥 호출을 실행한다. 실패 시 뒤의 값은 실행하지 않는다.
자동 병렬·롤백은 없고 같은 함수의 두 위치는 두 호출이다. 각 호출은 기존 권한·공유 예산·취소·출처·
영수증 경로를 쓰며, 같은 실행 재개에서 완료 영수증을 재사용하고 완료 불명 호출은 차단한다.
연산(산술·비교·이어 붙이기)의 피연산자·내장 함수 인자·보간·슬라이스는 값 자리다(2026-09-30 개정). 호출·`>>` 조합을 그대로 쓰며 원문 순서로 한 번씩 평가한다: `sum($행 >> [table:each]{return $it.금액})`, `"합 " + [fn:표기]{n:$x}`.
실행 여부나 횟수가 갈리는 자리 — 조건(`[if:]`·`[case:]`·반복)·조건 값(`?:`)·`and`/`or`·기본값 — 는 순수 식만 받는다. 순수의 기준은 효과다: pure 계약의 도구·함수·Callable·파이프를 직접 쓸 수 있다. 인자·캡처·하위 호출까지 검사하며 외부 읽기·쓰기·모델·미확정 효과는 거절한다. 순수 도구도 권한·공유 예산·근거 경계를 지난다.
**조건 값** `조건 ? 값1 : 값2`(2026-09-29 개정, 상상훈련 73회차 G73-1·사용자 판정)는 순수 식이다. 조건은 Bool만
받고(참거짓 흉내 없음), 고르지 않은 가지는 평가하지 않으며, 결과 타입은 두 가지의 합이다. `or`와 같은 층에서
오른쪽으로 묶여 `a or b ? x : y`는 `(a or b) ? x : y`, `c1 ? "A" : c2 ? "B" : "C"`는 가지 사슬이고, `>>`·`&`·`??`보다
강하게 묶는다. 가지 안의 호출도 같은 순수 효과 검사를 받는다. 파이프를 가지에 넣을 때는 괄호로 묶는다. 문장 단위 분기는 여전히 `[if:]`·`[case:]`다.
**날짜 산술** `date_add(날짜, 일수)`·`date_diff(a, b)`·`month_end(날짜)`(2026-09-29 개정, 상상훈련 75회차 G75-1·사용자 판정)는
공통 값 함수다. 입력은 선언된 ISO 8601 표기(`YYYY-MM-DD` 또는 시각)뿐이고 수선·추측하지 않는다. `date_add`는 정수 일수를 더해
입력과 같은 표기(날짜면 날짜, 시각이면 같은 구분자·정밀도·시간대)로 돌려주고, `date_diff`는 각 값이 적힌 달력 날짜의 차 a − b(일),
`month_end`는 그 달 말일 `YYYY-MM-DD`다. 문자열 우회(`split`)가 월 경계에서 `2026-11-0`을 내던 자리를 닫는다. 날짜 텍스트에 `- 1`
같은 산술을 쓰면 이 함수를 안내하며 거절한다.
**글자 뜯기** `find`·`find_all`·`from_json`(2026-12-17 개정, 사용자 판정)은 수집한 원문을 언어 안에서 읽기 위한 공통 값 함수다. 최근 30일에 실행자가 수집 저장본을 셸의 파이썬으로 연 호출이 892건(171 에피소드)이었고, 한 일은 낱말 주변 떼어 읽기·되풀이 덩어리 뽑기·본문 속 JSON 풀기였다 — 언어에 자리 찾기·정규식 포획·JSON 읽기가 없어서 결과를 언어 밖에서 읽었다. 저장본은 `[self:read]{path:source_ref.path}.data`로 값이 되고(text 전문·items 문단·원본 HTML — crawl 결과의 `source_ref.read`가 이 식을 싣는다), 그 글자를 이 함수들이 뜯는다. 정규식은 `fn:본문에서찾기`·`self:grep`과 같은 문법이며, 함수는 읽은 글자 밖의 것을 지어내지 않는다(수선·추측 없음).
객체·목록 안의 직접 제어 블록은 허용하지 않는다. 앞 문장이나 명시 함수 본문에 둔다.
설계·검증: [컨테이너 호출](../../docs/IBL_CONTAINER_CALLS_2026_09_26.md).
`len`, `has`, `get`, `json`, `number`, `text`, `abs`, `round`, `min`, `max`, `sum`,
`reduce(목록,초깃값,($누적,$행)=>식)`, `is_ok`, `unwrap`, `error_of`, `propagate`, `evidence`, `coalesce`, `isinstance`가 내장 함수다.
`coalesce(값, …, 기본값)`은 null이 아닌 첫 인자다(2026-12-23 개정). 인자는 보통 함수처럼 먼저 다 평가하고, 결과 형에서 앞 인자들의 null은 빠진다 — `f"{coalesce($m[2], '')}"`가 검사를 지난다. 실패를 잡는 `??`와 다른 일이다: `??`는 null에 듣지 않는다.
`isinstance(값, 종류)`는 값의 종류를 묻는다(2026-12-23 개정). 물은 가지 안에서 그 변수의 형이 그 종류로 좁혀져, 모양이 섞인 값(읽어 온 JSON)을 깊이 훑는 반복을 쓸 수 있다: `if isinstance($o, dict) { … $o.values() … } elif isinstance($o, list) { … }`. 재귀 호출은 없으므로 깊이 훑기는 쌓아 둔 목록을 `while`로 비운다.
정규식이 맞은 자리(`re.search`·`re.finditer`의 결과, `find_all`의 행)는 `$m[1]`·`$m[0]`·`$m["이름"]`으로도 묶음을 꺼낸다 — `$m.group(1)`과 같다(2026-12-23 개정).
람다 `=>` 뒤 줄바꿈을 허용한다. `number()`는 유한 숫자로 해석할 수 없으면
입력 미리보기·기대 타입을 포함한 `NUMBER_REQUIRED`로 실패한다. `number(value, fallback)`은 숫자 해석 실패만 명시한 fallback 값으로 돌려준다(예: `number("측정 실패", null)`). 두 인자는 보통 함수처럼 먼저 평가하므로 인자 계산 오류·예산 중단은 잡지 않는다. 반환 타입은 Number와 fallback 타입의 합이다. 숫자 의미는 value_semantics를 공유한다.
`has($행,"필드")`가 참인 분기·filter 뒤에는 그 필드의 존재를 인정한다(타입·비null 보장은 아님).
빈 목록 가지는 원소 타입을 지우지 않으며, 모델 schema의 새 열과 기존 입력 열을 함께 보존한다.

내장 함수도 Callable 값으로 전달한다. `$f=abs; return $f(-2)`와 함수 인자·기본값·콜백 자리는
같은 정적 검사·실행 계약을 사용한다. `[true]`, `[null]`, `[abs]`도 한 원소 목록이다.
레코드·목록·반환값의 Callable은 `$r.f(-2)`, `$fs[0](-2)`, `[fn:선택]{}(-2)`로 직접 호출한다.
위치 인자 호출의 파이프는 첫 인자에 주입한다: `-2 >> abs()` = `abs(-2)`,
`값 >> $f(다른값)` = `$f(값,다른값)`. 도구·`[fn:]`의 명명 인자는 선언된 receiver와 중복 명시 거절을 유지한다.
파이프는 원천→호출 대상→명시 인자→호출 순서로 한 번씩 평가한다. 새 필드·인덱스·반환값 호출은
대상→인자 순서이며 기존 ref/builtin/lambda 호출의 인자 우선 순서는 보존한다.
함수 값의 내장 계약·람다 캡처·입력 관계는 전달 뒤에도 검사한다. 알려진 잘못된 호출은 실행 전에
거절하며 미상 계약은 실행 검사와 `incomplete`로 남긴다. 계약 대안 64개 초과는 미확정으로 낮추고 사유를 보고한다.
한 컴파일 안에서 같은 입력 타입·정적 텍스트·캡처·함수 계약의 본문 분석을 재사용한다.
실행 결과·도구 호출은 캐시하지 않으며 쓰기 충돌과 호출 상한은 각 호출을 합성한다.
`preflight.analysis`는 본문 분석·재사용 횟수다. 진단은 원문 위치·대표 호출 경로와 `call_paths_omitted`를 보존한다.
`result_contract`와 함수의 `param_contracts`·특수화별 `result_contract`는 구조화된 계약이며 describe도 같은 정보를 쓴다.
Callable은 실행 내부 값이며 일반 JSON이나 외부 결과 값으로 전송하지 않는다.

어휘·명명 함수는 `&[self:read]`, `&[fn:처리]`로 실행 없이 참조한다.
`$op{path:$경로}`·`$r.worker{path:$경로}`는 대상→명시 인자 순서로 한 번씩 평가하며,
`$경로 >> $op{}`는 원천→대상→명시 인자 순서로 기존 receiver에 주입한다.
참조 바로 뒤에는 인자를 붙이지 않는다. 즉시 적용이 필요하면 `(&[fn:처리]){입력:값}`처럼 괄호로 분리한다.
내장 함수는 위치 인자, 어휘·명명 함수는 명명 인자, 람다는 위치 또는 매개변수 이름의 명명 인자를 받는다.
별칭·필수 인자·op별 계약·파이프 중복은 직접 호출과 같은 바인더가 판정한다.

람다의 생성·전달은 본문을 실행하지 않는다. 본문의 효과는 호출 시 합성하며 일반 실행 자리에서는
외부 읽기·쓰기·모델 작업도 받는다. 조건·조건 값·and/or·기본값과 map/filter/sorted/reduce·표 콜백은
실제로 적용할 부품의 순수성을 요구한다. 효과 있는 반복 작업은 each 본문에 둔다.
`get({f:abs},"f")`와 `.f`는 같은 계약을 보존한다. 기본값은 키가 없을 때만 쓰며 존재하는 null을 바꾸지 않는다.
함수·람다·내장·어휘의 분석 요약은 한 컴파일 안에서 공유하며 특수화 4,096개·분석 깊이 128 제한을
넘으면 이유와 실행 검사 의무를 남긴다. 분석 재사용은 실제 호출·영수증을 합치지 않는다.

작은 프로그램을 `[def:]`로 만든 뒤 `&[fn:이름]`을 더 큰 프로그램의 인자로 넘길 수 있다.
반복 가치가 생기면 기존 함수 저장·판본·회수 경로를 사용한다. 부품의 이름·캡처가 권한을 주지 않으며,
실제 잎 호출과 영수증 재사용은 현재 주체의 권한을 검사한다. 승인 대기는 기존 suspended/resume 경계를
유지한다. 같은 재개의 대상·캡처가 달라지면 지문 불일치로 거절한다.
Callable의 외부 JSON·Script·HTTP/MCP 전송은 지원하지 않으며 전송 오류는 내부 값의 경로를 표시한다.
원격 호스트에는 일반 입력과 프로그램 원문을 보내 그 호스트의 지원 사전에서 참조를 해소한다.
값 전용 평가기는 참조·명명 적용·도구 실행 권한을 얻지 않는다.
작성 예제: [부품 조합 가이드](../guides/ibl_component_composition.md).



### 개수를 적지 않은 호출 (2026-12-24)

`limit` 같은 개수를 적지 않았을 때의 뜻은 낱말이 무엇을 약속하는가로 갈린다.

- **검색과 최근·쪽 단위 목록**은 선언한 기본 개수가 그 낱말의 선택이다. 더 있으면 `truncated`·`total`과 선택 표식이 말하고, 명사의 `none`·`difference`는 그 표식을 보고 "없음"을 거절한다. `[self:grep]`도 여기에 든다.
- **열거**는 전부다. `[sense:sqlite]`는 SQL이 말한 행 전부(한 번에 10만 행까지), `[self:file_find]`는 맞는 파일 전부(시간 예산 안)를 낸다.
- 최댓값을 넘겨 깎인 요청, 채우지 못한 개수, 자원 상한에 걸린 결과는 여전히 덜 읽은 원천이라 거절한다.

근거와 새 낱말을 가르는 법은 [설계 20절](../../docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md)에 있다.

### 공통 값 연산 (2026-09-27)

식은 같은 함수 계약과 평가기를 사용한다. 문자열 함수는 Text를 받으며 숫자·Bool의
변환은 `text()`, 구조의 문자열화는 `json()`으로 명시한다. null을 몰래 문자열로 바꾸지 않는다. `== null`·`!= null` 뒤 삼항·if·조기 반환과 논리식은 해당 경로의 타입을 좁힌다. Bool 판별 필드가 있는 성공·실패 레코드도 filter의 람다 조건 뒤 해당 가지로 좁힌다. 보간 안에서는 `len(row.items)`와 `len($row.items)` 모두 같은 변수 참조다.

| 함수 | 인자와 결과 |
| --- | --- |
| map / filter | `map(list,($값)=>식)` → 변환한 목록, `filter(list,($값)=>Bool)` → 조건을 만족하는 원래 원소. 문자열·숫자·레코드 모두 지원, 콜백은 순수식이며 공통 실행 예산 적용 |
| format_number | `format_number(number, spec)` → Text. `",.2f"`는 천 단위 쉼표·소수 2자리, `".1%"`는 백분율. f/%·선택 쉼표·소수 0~28자리만 지원, 중간값은 짝수 반올림 |
| split | `split(text, sep=null, maxsplit=-1)` → List<Text>; null 구분자는 공백 분리 |
| replace / strip | `replace(text, old, new, count=-1)`, `strip(text, chars=null)` → Text |
| upper / lower / contains / join | `upper(text)`, `lower(text)`, `contains(text, part, exact=false)` → Bool(첫 인자가 목록이면 `값 in 목록`과 같다 — 2026-12-23 개정, exact는 글자에만), `join(sep, List<Text>)` → Text(`join(List<Text>, sep)` 순서도 받는다 — 구분자는 Text, 목록은 List라 타입이 자리를 가린다. 2026-12-05 개정). contains는 기존 부분일치 정책(NFC·대소문자 정규화)을 공유하고, `exact:true`(세 번째 인자)면 대소문자를 가리는 부분 문자열 판정(NFC만)이다 — 약어(AI·LLM)가 'painting'에 걸리지 않게(2026-09-29 개정, 77회차 G77-1) |
| find / find_all / from_json | `find(text, part, start=0)` → 처음 나오는 위치(Number) 또는 null. 글자 그대로 찾으며 위치는 len·슬라이스와 같은 NFC 관점이라 `$글[$i:$i+1500]`에 그대로 쓴다. null일 수 있으므로 산술 전에 `$i == null`을 검사한다(검사 없는 산술은 실행 전 거절). 앞 문맥까지 뗄 때는 `$글[max(0,$i-200):$i+1500]` — 슬라이스의 음수 시작은 끝에서 세므로 자리가 앞쪽이면 빈 글자가 된다. `find_all(text, pattern, limit=null)` → 겹치지 않는 일치마다 `{text, start, end, groups, named}` 한 행(원문 순서). pattern은 정규식이고 `groups`는 번호 묶음(맞지 않은 선택 묶음은 null), `named`는 이름 묶음의 Record다. 일치가 없으면 빈 목록, 잘못된 정규식은 `PATTERN`, 빈 글자에도 맞는 정규식과 빈 part는 `EMPTY_PATTERN` 실패. `from_json(text)` → JSON 텍스트 전체를 값으로(중복 키·NaN·앞뒤 군더더기는 `JSON_TEXT` 실패). 글 속에 묻힌 JSON은 `find_all`·슬라이스로 그 구간만 떼어 넘긴다. 셋 다 효과가 없어 조건·람다에 쓸 수 있다(2026-12-17 개정) |
| unique / union / intersection / difference | `unique(list)`, `union(a,b,...)`, `intersection(a,b)`, `difference(a,b)` → List |
| zip / enumerate | `zip(a,b,...)`은 가장 짧은 입력 길이의 행 목록, `enumerate(list,start=0)`은 `[번호,값]` 목록 |
| any / all | List<Bool> → Bool. 빈 목록은 각각 false/true. 입력 전체의 Bool 타입을 검사 |
| sorted | `sorted(list,key=null,reverse=false)` → 안정 정렬 목록. 필드 이름 key는 table:sort와 같은 숫자·날짜·텍스트·결측 순서이며 결측은 양방향 모두 뒤로. 비어 있지 않은 전체 행에 필드가 없으면 실패. 콜백 또는 null(값 자체) key는 비교 불가능하면 실패 |
| keys / values / entries | Record의 키·값·`[키,값]` 목록. 레코드의 필드 순서 보존 |
| from_entries | `from_entries([[키,값],…])` → 열린 Record. 각 항목은 정확히 두 원소, 키는 Text만 허용하며 원문·순서를 보존. 빈 목록은 `{}`, 중복 키는 `DUPLICATE_KEY` 실패. 필드 미상은 관측 불일치가 아니므로 `UNOBSERVED_FIELD` 경고를 만들지 않음; 선택 키는 has/get으로 조회 |
| date_add / date_diff / month_end | `date_add(날짜, 일수)` → 같은 표기의 Text, `date_diff(나중, 먼저)` → 달력 날짜 차(일). 거꾸로 쓰면 음수, `month_end(날짜)` → 그 달 말일. 입력은 ISO 8601(`YYYY-MM-DD`·시각)만 |

위 표의 `=`는 기본값 설명이다. 이름으로 받는 인자는 `key`·`reverse`·`start`·`ndigits`·`sep`·`maxsplit`뿐이다.
텍스트 비교·탐색과 len·인덱스·슬라이스의 위치는 NFC 관점이다. replace/split/strip은
NFC로 일치 구간을 찾고, 반환할 때는 그 밖의 원문 조각을 보존한다. 글자 메서드(splitlines·partition·rsplit·removeprefix·title·zfill·center 등)와
정규식(re.findall·split·sub·finditer)도 같다(2026-12-23 — 일부가 합쳐진 글자로 바꿔 돌려주던 것을 고쳤다). join·덧셈·text·보간은
전달받은 문자열을 정규화하지 않는다. upper/lower는 대소문자만 변환한다. 치환할 새 문자열도
입력 그대로 쓴다. 단, 슬라이스·구분자·치환이 하나의 정규화 결합 구간 내부를 가르면
그 경계 조각만 NFC 글자로 반환한다. NFD 한글 음절 전체를 선택하면 원래 자모열을 반환한다.
레코드 키는 원문 그대로이며 `get/has/[]` 조회와 `**` 병합도 원문 키를 구별한다.
따라서 NFC/NFD 문자열 동등성과 레코드 키 조회는 별개다. 업무 동등성으로 색인하려면
[키 대응표 예제](../guides/ibl_composition_keys.md#문자열-동등성과-레코드-조회-키를-구별하기)를 따른다.
파일 접근에는 목록의 원래 path를 쓴다(2026-10-09 원문 보존 개정).
contains의 공백·제어문자만 있는 검색어는 원문대로 검색한다. 빈 검색어는 빈 패턴으로 참이다.
NFC는 한글 음절을 합치지만 모든 이모지의 시각적 글자 수를 세는 grapheme 규칙은 아니다.
소수 리터럴은 Decimal을 유지하고, JSON 입력의 소수도 산술·집계 때 십진 표기로 변환한다(기본 십진 정밀도 28자리).
나눗셈·분수 거듭제곱이 정확히 떨어지지 않으면 결과는 근사값이고 실수(float)로 돌려준다(`1/3`, `2**0.5`). 정확히 떨어지면 그대로다(`0.3/0.1`은 3, `1/4`는 0.25).
최단 십진 표기의 유효 자릿수가 15를 넘는 실수는 적힌 십진수가 아니라 근사값으로 본다. 근사값이 낀 산술·`sum`·`min`·`max`는 전부 실수로 계산하고 결과도 실수다.
그래서 `54/934*100`은 5.781584582441114이고 `json()`·도구 인자에 그대로 들어간다. 자릿수를 정하려면 `round(값, 자릿수)`를 쓴다.
(2026-10-01 개정. 이전에는 근사값의 표기를 정확한 십진수로 곱·합해, 실수가 담지 못하는 자릿수가 생기는 값에서만 정밀도 오류가 났다 — `54/934*100`은 실패, `50/976*100`은 통과.)
`//`는 음의 무한대 방향으로 내린 정수를 반환한다. `text()`·보간은 정수값 소수를 `6.0` 대신 `6`으로 표시한다.
입력 경로와 무관하게 같은 십진 표기는 같은 산술·반올림을 사용한다. 원 입력의 wire 타입 자체를 바꾸지는 않는다.
동등·순서·정렬·중복 제거와 관계 키도 같은 십진 관점을 사용한다. 비교 전에 Decimal을
float로 접지 않으므로 `0.10000000000000001`과 `0.1`은 다르다. 숫자로 인정하는 문자열
표기 규칙은 유지하며, 그룹 키의 문자열·Bool 구별도 유지한다.
round의 정확한 중간값은 짝수 쪽으로 반올림한다. `round(12.345,2)`는 12.34다.
`19.9*3`은 59.7, `sum([0.1,0.2])`는 0.3, `round(2.675,2)`는 2.68이다.
`json()`과 공개 JSON 경계는 십진 표기가 float 왕복 뒤 같은 유한 소수를 숫자로 보낸다.
근사 실수는 언제나 왕복하므로 이 경계에서 막히는 것은 자릿수가 긴 *정확한* 십진수뿐이다(예: `123456789.123456789*2`).
정밀도 손실·비유한 수·Unit/Callable/Result/ForeignRef 등은 실패하며 json()이 오류 봉투를 성공 문자열로 만들지 않는다.
`json()` 인자의 알려진 비호환 타입은 목록·레코드·분기 안까지 실행 전에 거절한다.
미확정 타입·열린 레코드의 추가 필드는 실행 시 검사로 남기고 관측 예시를 타입 보장으로 쓰지 않는다.
`try/catch`·fallback 안의 값 오류는 실행 시 복구할 수 있다. Result는 `is_ok`로 구분해
성공은 `unwrap`, 실패는 `error_of`에서 필요한 필드를 선택한 뒤 JSON으로 변환한다.
`json()` 실패의 `diagnostic.details`는 원인(`reason`)·값 경로(`path`)와 해당 시 값 타입
(`value_type`)을 보존한다. 안내는 정밀도 손실·비유한 수·지원하지 않는 타입·중복 키·순환 참조를
구별한다. Unit/Callable 오류에 숫자 반올림을 권하지 않으며, 오류 보고의 typed partial을
JSON에서 생략할 때는 이를 표시하고 원형은 값 와이어·결과 참조로 별도 보존한다.
사람용 value도 왕복 가능한 소수를 숫자로 표시하고 그 밖의 소수는 태그로 보존한다.
value_wire의 Decimal 타입·원문은 항상 보존한다.
목록 집합 연산은 `values_equal`로 비교하며 처음 나온 대표 값과 순서를 보존한다.
숫자 표기·텍스트·날짜 관측도 기존 동등 계약을 따른다. 날짜와 시간의 관측 비교는
엄격한 수학적 동치 관계가 아닐 수 있으므로 결과는 입력 순서의 대표 선택이다.
독립 Set 타입은 없다. 행의 키 기준 교집합·차집합은 `table:join`의 `how:"semi"/"anti"`다.
집합 후보 색인은 동등성의 대체가 아니며, 충돌 후보는 원래 비교로 확인한다.

`$목록[시작:끝:간격]`과 문자열 슬라이싱은 끝 제외·음수 경계를 지원한다. 간격 0은 오류다.
정수 인덱스도 음수를 허용한다. `{**$기본, key:값, **$추가}`는 왼쪽부터 평가하고 뒤 필드가
앞 필드를 대체한다. 펼칠 값은 Record다. 함수·도구 인자에도 같은 표기를 사용하고,
최종 인자는 기존 필수·타입·별칭·파이프 충돌 검사를 받는다. 중복 명시 키는 오류다.
each의 mode/on_error/parallel은 기존 정적 옵션 계약을 지킨다. 동적 펼침으로 들어온 옵션은
뒤에서 리터럴로 명시한다.

삼중 따옴표(`"""…"""`, `'''…'''`)는 실제 여러 줄 본문을 받으며 f 접두면 기존 보간을 사용한다.
`assert 조건, "메시지", {상세:값}`은 Bool 조건을 검사한다. 메시지·상세는 선택이며
실패할 때만 평가한다. 성공은 Unit, 실패는 `ASSERTION_FAILED`로 위치·상세·근거를 남긴다.
try/catch로 복구할 수 있고 finally는 실행된다. 타입 검사나 임의의 업무 품질 보증을 대체하지 않는다.
순수 연산의 반복·정렬·집합 비교도 공유 단계·시간·취소 예산을 소비한다.

## 반환·분기·반복

`return`은 가장 가까운 프로그램·함수·each 콜백·병렬 가지에서 즉시 반환한다.
if/try는 반환 프레임을 만들지 않는다. finally는 거치며 finally 안 return은 금지다.
명시 return이 없으면 마지막 문장 값이 결과다. 할당·정의·빈 블록은 Unit이며 null과 다르다.
모든 경로가 반환한 뒤의 코드는 반환형에 섞이지 않지만 정적 오류 검사는 유지한다.
catch/finally는 실패 직전까지 재대입한 값을 읽는다. 기존 변수는 진입값으로 롤백되지 않으며,
실패 위치에 따라 타입이 달라질 수 있으면 실행 시 검사한다. 복구에 필요한 변수는 try 전에 초기화한다.

- `[if:Bool 식] { ... } [else] { ... }` — else 생략은 Unit.
- `[case:식] { [when:식] {...} [when:식] {...} [else] {...} }` — 같은 값인 첫 가지.
- `[try] {...} [catch] {...} [finally] {...}` — `$error`는 코드·종류·위치·부분 결과·증거를 가진 FailureView.
  도구 실패의 원 응답은 `$error.details.tool_result`에 보존한다. 이미 수행된 파일 저장·계산값·오류 내역을
  여기서 읽을 수 있지만, 이 보존은 `partial` 선언이나 실패 종류·권한·완료 판정을 바꾸지 않는다.
  모델 표시의 `tool_failures`는 크기를 제한한 도구 주장과 원문 `read_args`다. 생략된 상세는 저장 결과에서
  회수하며 외부 변경을 재실행하지 않는다. 원문·상황 참조에도 기존 접근 권한과 비밀 마스킹이 적용된다.
  블록의 값은 마지막 문장이다(`$w = [try] { …; {칸: 값} } [catch] { {칸: 값} }`). `return`은 블록이 아니라 함수 전체를 끝낸다 —
  대입 오른쪽 블록(`[try]`·`[if:]`·`[case:]`)의 모든 경로가 return이면 대입이 일어나지 않고 뒤 문장은 실행되지 않는다(검사 경고 BIND_RETURNS).
- `[repeat:횟수] {...}`, `[repeat:while Bool 식] {...}`, `[repeat:until Bool 식] {...}`.
  i는 0부터 시작하며 while 조건과 본문은 현재 회차 번호를 읽는다. until은 본문 실행 후 조건을 검사한다.
  횟수 식은 바깥 범위에서 한 번 평가하고, 중첩 반복이 끝나면 바깥 i를 복원한다. repeat은 Unit이며 현재 프레임에 대입한다.
  until·고정 양수 횟수의 본문에서 모든 진행 경로가 정의한 값은 뒤에서 쓸 수 있다. 0회 가능 경로의 값은 미리 초기화한다.
- `>>` 성공 값 전달, `&` 가지 순서 목록(자동 펼치기 없음), `??` 잡을 수 있는 실패만 폴백.
  우선순위는 괄호 > `&` > `>>` > `??`다. 빈 목록·빈 문자열·null은 폴백하지 않는다.
  왼쪽 낱말 자체가 준 유효한 부분 값은 유지한다. 왼쪽이 `[fn:이름]{}`이고 본문이 조회 대입 한 문장과
  행 목록 반환 한 문장이면, 받은 행이 있을 때 원래의 `map`·`filter`·슬라이스를 적용한다. `source_complete:false`는 남는다.
  그 밖의 내부 실패나 변환 실패는 오른쪽으로 간다. 취소·권한·예산 오류는 전파한다.

부분 행을 복구하는 함수는 `$r=[노드:조회]{...}`와 `return map($r.items,($행)=>$행.이름)[:5]`처럼 쓴다.
직접 호출한 읽기가 계약 검사에 맞는 비어 있지 않은 목록이나 `items` 목록을 실어 실패한 경우에만 적용한다.
반환식은 그 목록 자체 또는 그 위에 쌓은 행별 `map`·`filter`와 슬라이스다. 행별 람다와 범위는 조회 결과 전체를
다시 참조할 수 없고 호출은 내장 함수로 한정한다. 행을 추린 결과가 0건이어도 원천 전체의 0건을 뜻하지 않는다.
집계, 단건 선택, 추가 호출, 인자·파이프·each 내부 실패에는 이 규칙이 적용되지 않는다. 더 복잡한 처리는
`catch`에서 `$error.partial`을 검사한다. 원천의 실패 영수증은 남고, `recovered` 근거의 `partial_rows`와
`projected_rows`가 입력과 반환 행 수를 구분한다. `incomplete_sources`에서 누락을 확인한 뒤
[읽기 재사용 규칙](../guides/ibl_composition_tools.md)에 따라 필요한 조회만 다시 시도한다.

`[table:each]{mode:"map"}`가 기본이다. 각 입력당 결과 하나이며 반환 목록은 중첩 목록으로 남는다.
`mode:"flat_map"`은 반드시 List를 반환하고 한 겹만 펼친다. `mode:"effect"`는 Unit을 반환한다.
몸통이 Unit이면 map 결과도 Unit이며 입력 행을 몰래 되돌리지 않는다.
`parallel:1~8`은 출력 순서를 바꾸지 않는다. 중첩 병렬은 작업자 폭증을 피하기 위해 내부를 순차 실행한다.
each는 바깥 값을 읽을 수 있지만 재바인딩하지 못한다. `$it`·`$i`·`$error`는 그 블록 안에서 읽기 전용이다.

기본 실패 정책은 stop이다. `on_error:"collect"`는 map에서만 가능하며 `List<Result<T>>`를 반환한다.
`is_ok`, `unwrap`, `error_of`로 다루고 Err의 unwrap은 실패한다. `limit`은 없으며 의도한 표본은 앞에서 take/filter한다.
순차 프로그램은 실패 즉시 멈춘다. 계속해야 하는 곳을 try/catch로 명시한다.

## 도구 경계

사전에 `callable_contract`가 있으면 그 값 계약을 사용한다. 나머지 설치·활성 어휘는 JSON 도구 어댑터와 잎 라우터를 통해 호출한다. `edition:2, describe:["self:read"]`로 실제 계약을 읽는다.
`read_resources`·`write_resources`는 자원 종류→인자 이름의 완전한 접근 범위 선언이다(예: `{file:path}`).
reuse는 두 실행에서 이 범위의 충돌을 함께 검사한다. 선언·실제 경로 해소가 불명확하면 전체 충돌로 다룬다.
파일의 정규 경로·상하위 경로·하드 링크를 비교하며, 회원 기기의 원격 경로를 허브의 로컬 파일로 추측하지 않는다.
모델이 외부 상태도 바꾼다면 `model` 이외에 그 효과를 함께 선언해야 한다. `model`만으로 읽기 결과를 무효화하지 않는다.
`registered-json/1`·`legacy-envelope`는 현행 값과 Python 도구를 연결하는 봉투 계약이다.
아래는 값 모양을 고정한 네이티브 연결이다:

| 어휘 | 입력/결과 |
| --- | --- |
| table:filter | items(레코드 행·문자열·숫자 등 어떤 원소의 목록이든)와 `where:($x)=>Bool` → 같은 원소의 List |
| table:select | items와 columns(열 목록 또는 Record 반환 콜백) → List<Record> |
| table:compute | items와 `set:($r)=>Record` → 새 필드를 합친 List<Record> |
| table:sort | items, by(Text), descending(Bool, 선택) → List<Record> |
| table:take | items, n(0 이상 정수값 Number; 2.0·4/2도 허용) → List |
| table:join | left/right 또는 inputs(파이프 자리), on → items Record. 두 출처의 목록·봉투를 그대로 받는다. |
| table:merge / table:union | left/right 또는 inputs(파이프 자리) → items Record. 두 개 이상 출처·빈 목록·부분 실패를 보존한다. merge의 by는 중복 키다. |
| self:time | format 선택 → Text. JSON처럼 생긴 포맷도 원문 문자열로 반환한다. |
| self:read | path → `{text:Text,blocks:List<Record>,data:Unknown}`. 확장자로 텍스트/PDF/Office를 해소한다. pages/tables/sheet/max_rows 등은 조회한 계약대로 지정하며 표·시트·이미지·범위 원문은 data에 보존한다. |
| self:write | path, content(Text; 파이프 자리) → 파일 영수증 Record. 기존 쓰기 보호·outputs 경로 규칙 적용. |
| self:list | path, pattern·hash 선택 → List<Record>. 로컬 mtime_ns는 정밀 시각(Text); hash:true는 파일 전체를 읽어 sha256 추가(중간 변경·읽기 실패는 오류). 기본은 내용 미읽기 |
| self:edit | path, new_string, old_string 또는 start_line → 편집 영수증 Record. 줄 번호·별칭·동일 파일 병렬 쓰기를 검사한다. |
| self:grep | pattern, path, output_mode → items/total/truncated Record. content/count/files_with_matches에 따라 행 필드 계약을 해소한다. |
| sense:search | query 또는 queries, source; gnews/hn은 headlines 가능 → items Record. source·curate에 따른 요구 입력·모델 효과를 검사한다. |
| sense:crawl | url, op(content/links/metadata) → 원문 봉투 Record. content는 text/title/url/items가 있으며 원천 누락은 실패와 partial로 보존한다. |
| self:script | id, args(Record; 파이프 자리) → 등록 계약의 값. 기존 등록은 JSON stdin/stdout을 값으로 연결하며, 새 wire 계약도 지원한다. |

계약은 aliases·required_any·requires(인자 동반)·exclusive(동시 입력 금지)·enums·integers·minimum·maximum·nonempty와 리터럴 조건 variants를 선언할 수 있다.

**요구 권한 `requires:`(액션 레벨, 2026-10-05 ② 권한 연결)** — 인자 계약의 `requires`(인자 동반)와 다른 키다. 액션 선언에
`requires: {principal: [owner|member|body|portal|anonymous …], min_level: n, human_confirm: true, ops: {op: {…}}}` 를 두면 실행기 관문
(`action_requires.gate`, `execute_ibl` 의 잎 — 판본 2·함수 전개·each 하위 전부)이 요청 주체(`principal.current()`, 전송 관문이 세움·좁힐 수만 있음)의
종류·등급을 대조하고, `human_confirm` 이면 **사람 승인 토큰**을 요구한다. 토큰은 `/ibl/approve`(사람 통로 — 런처 세션·로컬 브라우저 출처)가
`approval_required.challenge` 에 대해 발급하며, challenge 는 주체·액션·op·**요청 지문(code+inputs)** 의 해시라 승인 뒤 내용을 바꾸면 맞지 않고,
1회·120초다. 표면은 거절 봉투의 `approval_required` 를 보고 사람에게 묻고 같은 요청을 `approval` 과 함께 한 번 재전송한다 — 매니페스트 변경 없음.
`exists: "모듈:함수"` 를 함께 선언하면 관문이 사람에게 묻기 **전에** 그 함수(원 인자)로 대상 존재를 확인한다 — 없는 대상은 승인을 묻지 않고 그 실패 봉투(`error_type: not_found`)로 거절한다(2026-10-07 28회차 L28-4, 첫 소비자 `self:switch`·`self:project` 의 delete).
세 사실(누구인가 / 무엇이 허용됐나 / 사람이 이 변경을 승인했나)은 각각 principal·requires·토큰이 맡고 하나로 뭉개지 않는다.
첫 소비자: `[self:package]{op: activate|deactivate, profile}`(owner + human_confirm). `requires` 구조는 빌드(`validate_requires`)가 검사한다.
사람 통로는 셋이다(모두 토큰을 발급만 하고 소비는 관문): `/ibl/approve`(표면 왕복), 조종실 HTTP `/vocabulary/{id}/activation`(사람 표면 증명 뒤 같은 낱말을
관문 위로 보내는 **얇은 통로** `api_vocabulary.run_ibl_as_human` — 라우트는 HUMAN_AUTHORITY 를 직접 건네지 않는다), 업무기록 `/records/spaces/{space}/confirm`
(둘째 소비자 — 주체·`self:record`(apply)·변경 내용 지문 `request_hash` 에 묶인 같은 토큰, 공간별 confirmations 표는 은퇴). 어휘 낱말이 없는 HTTP 창(바탕화면·
가져오기·외부사용자)은 ⑩ 뒤에 같은 길을 간다. 회원 승인 통로(`/m/approve`)는 회원이 닿는 human_confirm 액션이 생길 때 그 첫 소비자와 함께 연다.
검사와 실행은 같은 선언을 소비한다. 동적 선택자는 실행 직전 검사로 남긴다.
`{"$list": {필드: 타입}}`은 구조를 가진 목록 행의 타입 선언이다.
`describe:["fn:이름"]`은 컴파일러가 검사한 저장 함수의 입력·반환·효과·미확정 경계를 본문 없이 돌려준다.
코드와 함께 온 조회는 실행기의 이름 해소 순서대로 그 코드의 지역 정의를 먼저 찾는다(`source:"program"`, 70회차).
병렬 가지가 읽고 쓰는 대상은 호출의 자원 선언과 실제 인자로 정한다. 파일 경로는 리터럴·변수·기본값·문자열 연결·보간에서 해소한다. 정수 항목으로 만든 `f"${$it}"` 경로도 병렬 반복 시작 전에 확인한다. 경로는 실행 시 잠금과 같은 방식으로 정규화하므로 `a.txt`와 `./a.txt`, 같은 파일의 심볼릭 링크가 겹친다. 기기 영역(`limb`)에서도 등록한 별칭과 기기 ID는 같은 기기를 가리킨다.

읽기끼리는 같은 대상에 접근할 수 있다. 한쪽이 쓰면 양쪽의 영역과 대상을 대조한다. 값이 가지 안에서 정해져도 영역이 선언돼 있으면 그 영역 안의 접근과만 겹친다. 영역 자체를 모르는 접근은 다른 가지의 쓰기와 독립임을 보장할 수 없다. 효과를 알 수 없는 호출이 병렬 가지에 있으면 검사에서는 `PARALLEL_RESOURCE_UNKNOWN` 경고를 내고, 실행에서는 `PARALLEL_RESOURCE_CONFLICT`로 거절한다.

연산마다 읽고 쓰는 대상이 다를 때는 해당 `op`의 선언을 사용한다. 읽기 전용 연산에는 낱말의 쓰기 선언이 적용되지 않는다. 등록 스크립트도 자기 계약에 선언한 자원을 같은 방식으로 검사한다. [자원 선언 형식과 예시](../guides/ibl_v2_adapter.md#자원-선언)

반환 뒤 코드·0회 반복·빈 each는 정적 오류 검사를 유지하되 실행 가능한 쓰기에 넣지 않는다.
`&` 가지와 병렬 each 반복 모두에 적용한다. 흐름 합류로 값이 둘일 수 있거나
실행 값에 따르는 자원은 증명하지 않는다. 컴파일 진단 코드마다 전용 안내가 있으며 범용 문구로 떨어지지 않는다.

새 사전 항목은 선언된 어댑터로 확장한다. 파서에 업무 액션 이름을 넣지 않는다.
일반 값에 자동 봉투 추출은 없다. 사전의 고정 경로 또는 명시 문서 어댑터가 도구별 결과를 정규화한다.
의도한 selection·화면 preview와 원천 누락을 구분한다. 원천 누락은 Fail + partial이며
`$error.partial`을 명시적으로 사용해도 `source_complete:false`는 남는다.
권한 거절·취소·예산 고갈·프로토콜 미지원은 기본 catch/fallback으로 성공 처리하지 않는다.

## 작업 접수증과 대기 — 긴 작업의 공통 관찰·제어 (2026-10-05, 설치 목록 ③)

수명이 다른 셋을 섞지 않는다 — **목표**(`[self:goal]`, 라운드를 거듭하는 의지) / **작업**(한 실행: 위임 task·script job·guestpc 명령·
신문 발행·강의 렌더·노트북 색인·시트 엔진 작업) / **티켓**(`ticket`·`/ibl/recover`, HTTP 연결 복구). 이 절은 둘째의 계약이다.

**접수증(통화 1종)** — 긴 작업을 시작하는 낱말은 즉시 이 모양을 돌려준다. 접수는 완료가 아니다:
`{success: true, accepted: true, task_ref: {kind, task_id[, owner]}, state: "queued"|"running", accepted_at[, status_url], …}`.
옛 키(`job_id`·`queued`·`status`)는 호환으로 남지만 **읽는 열쇠는 `task_ref`** 다. 종류(kind)는 몸의 명사 — `delegation`(owner=system|프로젝트)·
`script`(신문 앱 발행 포함)·`guestpc`·`lecture_video`·`notebook_source`·`sheet_op`(owner=자료 id).

**사람의 답도 작업 결과다.** `[self:ask_user]{title,fields,context,within}`은 질문을 남기고 `kind:question` 접수증을 즉시 돌려준다. `fields`는 앱 form 선언이며 `select`는 `multiple:true`도 받는다. `context`는 근거 글 또는 행 목록, `within`은 선택 기한(양의 정수와 s·m·h·d, 기본 무기한)이다. 같은 주체·프로젝트의 제목·필드·근거가 같은 열린 질문은 첫 접수증과 기한을 유지한다. 회원 대화는 기기·대화별로 분리한다.
`wait` 성공 시 `result`에는 각 key의 값(선택 입력이 비면 null)과 `answered_by`·`answered_at`이 있다. 거절은 cancelled, 만료는 failed(expired)로 끝난다. `check`의 `HUMAN_INPUT`은 질문 가능성과 방문 상한을 알린다. 주인은 조종실 물음함 또는 대화·앱에서 답한다. 회원은 서명한 대화 요청에서만 재개한다. [작성 예시](../guides/ibl_composition_tools.md)를 참고한다. 재개가 거절된 뒤(2026-12-17 수리): `reuse:{run_id}`로 다시 실행하면 그 실행이 받은 답은 내용(제목·필드·근거)이 같은 질문에 그대로 이어진다 — 읽기 영수증의 재사용 열쇠와 달리 언어 구현이 바뀌어도 유지되며, 거절·만료한 질문은 이어받지 않는다. 답을 기다리던 자동 재개가 `RESUME_CHANGED`로 거절되면 멈추기 전에 상태를 바꾼 호출이 없을 때에 한해 같은 요청을 `reuse`로 한 번 다시 돌리고, 있으면 거절과 이어 돌리는 법을 알린다.

**읽는 낱말 하나** — `[self:task]{op: status|wait|cancel, ref: $r.task_ref, timeout}`. 접수증 통째·`task_ref`·`"kind:id"` 문자열 전부 ref 로 받는다.
`op:"wait"`에서 `timeout:30`과 별칭 `wait:30`은 모두 30초를 뜻한다. 둘 중 하나만 지정한다. 프로세스 출력을 읽을 때의 `wait_ms`는 밀리초 단위다.
- `status` → 투영 `{task_ref, state, terminal, timed_out, result(succeeded 일 때만 값), failure(작업의 실패 사유), progress, accepted_at, elapsed_s}` — **칸은 항상 같다**(선언된 닫힌 Record, 2026-10-07).
  `accepted_at`·`elapsed_s` 는 **접수 기준 시계**(접수 시각, 접수부터 지금·끝났으면 종료까지의 초. 어댑터가 모르면 null) — `wait` 의 `timeout` 은 그 호출이 기다린 시간이라, 접수와 대기가 다른 프로그램이면 "접수 후 N초"는 `elapsed_s` 로 센다.
  실패한 작업도 값으로 답한다. `error` 는 투영의 칸이 아니라 이 낱말 호출의 실패(모르는 작업·기다린 작업의 실패)에만 실리고, 그때 투영 칸은 `$error.details` 로 읽힌다.
- `wait` → 종료 상태까지 유한 대기(기본 60초·상한 240초) 뒤 투영. **시간 초과는 실패가 아니다** — `timed_out: true` 와 현재 상태를 **값으로** 돌려주고(프로그램은 계속된다)
  같은 ref 로 다시 기다린다. `$r = [self:task]{op: "wait", ref: $receipt.task_ref}` 뒤에는
  `[if:$r.result == null]{return $r}`처럼 접수증과 상태를 보존한다. 값이 있으면 작업별 반환 구조에 맞게 다음 낱말에 넘긴다.
  `get`도 첫 인자가 Record여야 한다. `check`의 `RESULT_ACCESS`는 선언에 따른 경고이며 실제 완료 여부를 확인하지 않는다.
- `cancel` → 어댑터가 확인한 사실만: 요청을 남겼으면 `cancel_requested`, 멈춘 것을 확인했으면 `cancelled`. **이미 끝난 작업은 값**(종료 투영 그대로 —
  작업의 사정이지 호출의 실패가 아니다, 2026-10-07 긴문장 27회차). 살아 있는데 취소를 지원하지 않는 종류만 현재 상태와 함께 거절(`$error.details.state`).
  지원 종류: `script`(러너가 표식을 보고 스크립트와 자손을 끝낸 뒤 `cancelled` 기록)·`guestpc`.

**상태 어휘(한 벌)**: `queued · running · waiting_children · cancel_requested · succeeded · failed · cancelled · interrupted · unknown`.
`timeout`(대기자의 사정)≠`failed`(작업의 사정) · `cancel_requested`≠`cancelled` · `interrupted`(실행자가 종료 기록 없이 사라짐)≠`failed` ·
`unknown`(이 몸이 모르는 작업 — 유실·재기동·회수됨·남의 작업)은 실패로 꾸미지 않는다. 재접속(ticket 회수)≠재실행(새 task).

**어댑터 뒤의 실행기** — 저장소는 각자 그대로(`backend/base/task_receipts` 는 통화·상태 어휘·등록부만). 등록은 두 길: 코드(몸의 명사 —
위임은 `routing_system.register_all` 주입) / 데이터(사전 — 패키지 `ibl_actions.yaml` 최상위 `task_kinds: {kind: "모듈:함수"}`, 모르는 kind 를
처음 만나면 설치 패키지에서 적재; `<함수>_cancel` 이 있으면 취소 어댑터). 잠든 패키지의 작업은 `unknown`.
아직 접수증이 아닌 것(다음 차수): 사진·PC 스캔(HTTP 전용 동기 경로)·
표면 `await:` 선언(접수증이면 진행률·취소·완료 재조회 — 렌더러 2곳의 폴링 코드 은퇴는 그때).

**에이전트 백그라운드 접수증의 보존**: 시스템 AI·프로젝트 에이전트의 `tasks` 종료 행은 재기동 때 전부 삭제하지 않고 30일간 보존한다. 보존 기간이 지나 정리된 행은 `task_tombstones`에 종료 상태·시각을 남긴다. HTTP 조회는 미접수/다른 소유자(404)와 보존 만료(410)를 구분하며, 만료된 결과 전문을 복구했다고 주장하지 않는다. 이 정책은 모든 `task_ref` 종류의 공통 보존 기간이 아니다. 구현은 `boot_common.py`·`delegation_tasks.py`다.

## 실행 증거와 값 전송

`value`는 사람이 읽는 값, `value_wire:{protocol:"ibl-value/1",data:...}`는 모든 컨테이너를 태그한 손실 없는 값이다.
ForeignRef를 포함한 값은 `ibl-value/2`로 전송한다. 외부 참조는 공급자·소유자·환경·실행 세대에 묶이며 최상위 실행 종료 때 만료된다. 사물(`thing`)이나 명사값이 든 값은 `ibl-value/3`이다. `value_protocols`로 지원 프로토콜을 지정할 수 있다(생략하면 /1·/2). Unit·Result·Decimal·ForeignRef는 일반 JSON 레코드로 위장하지 않는다. 타입을 보존할 소비자는 wire를 읽는다.
`success`와 `source_complete`는 각각 실행 성공과 관측된 원천 완전성이다. 작업 품질의 자동 판정은 아니다.
`evidence($x)`는 값 및 분기 조건의 보수적 의존 DAG를 읽는다. 정확한 행별 출처 추적은 아니다.
빈 합산·조기 반환·실패 복구·finally와 병렬 실패에서도 실제 평가한 근거를 보존한다.
분기·반복·catch 안에서 대입한 값은 실행 조건의 근거도 유지하며, 병렬 작업자끼리 근거를 섞지 않는다.
`source_map`, node_id, invocation_id로 반복 호출과 원문 위치를 연결한다.
같은 구문·같은 근거의 성공 식은 DAG 노드 하나와 `evaluations` 횟수로 합친다. 도구 호출·함수 반환·실패·복구 사건은
개별로 보존한다. 이는 값별·행별 실행 이력이 아니라 보수적 근거 연결이며 `evidence()`도 같은 DAG를 읽는다.
모델 표면은 요약과 result_ref를 받고, 앱/직접 HTTP는 전체 결과를 받는다. 전체 증거와 값은 기존 read_result로 회수한다.
모델 표시 사본은 크기와 무관하게 최상위 `value_wire`·`partial_wire`의 중복 본문을 생략한다. 저장 원본·앱 응답의 wire와 `result_ref`를 통한 타입 복원은 유지하며, 기존 미리보기·전달 한도 판정 뒤에만 생략한다.
실행 경고는 내용·심각도·힌트·관측 사실·원문 위치를 표시하고 긴 호출 경로는 `metadata_details.precheck_warnings.read_args`로 조회한다. 사용 능력 기록은 같은 응답 안의 동일한 신원·판본·결과만 `count`로 합치며, 상세는 `metadata_details.capability_usage.read_args`로 읽는다. 표시의 `detail_index`·`detail_indices`는 저장 원본 목록의 인덱스다. 상세 조회 안내까지 포함해 더 작아지는 경우에만 접는다. 업무 값·실패·불완전성·재개 계약과 원본은 유지하며, `result_ref`에는 실제 읽기·입력 인자와 한도를 남기고 반복 사용 설명만 생략한다.
`read_result:{calls:true}`는 현재 턴과 같은 행위자의 바로 앞 턴들이 실행한 호출 목록(프로그램 `input.id`·결과 `result.id`·실패 여부)을 돌려준다 — 같은 일을 다른 자료로 반복할 때 통과한 프로그램을 읽어 다시 쓴다.
result_ref의 읽기·`$ref` 입력은 그 결과를 만든 턴과, 같은 에이전트·프로젝트·요청 주체의 바로 앞 턴들(최근 8개)에서 유효하다. 앞 턴 값은 원문 인증이 확인된 것만 넘기고 `from_turn`으로 출처 턴을 밝힌다 — 그때 조회한 값이며 원천의 현재 상태가 아니다. 다른 행위자의 턴·더 오래된 턴의 결과는 원천을 다시 조회한다.
`result_ref.value_chars`는 업무 값의 JSON 문자 수로, 증거를 포함한 `chars`와 구분한다.
병렬 실패의 성공 가지는 `partial_reads`, 실패 가지 안에 남은 자료는 `failed_partial_reads`로
직접 조회한다. 후자는 원래 가지 경로·불완전 상태·부분 봉투와 진단의 읽기 참조를 함께 제공한다.
`branch_path`는 바깥부터의 가지 번호다. 기본 `read_args`가 `items`를 선택해도 오류 행은 남는다.
부분 봉투 전체는 `partial_read_args`, 실패 원인은 `diagnostic_read_args`로 읽는다.
`failed_partial_reads_omitted`는 생략한 참조 수이며 `failed_partial_scan_incomplete:true`면 탐색도 일부다.
새 실행은 중첩된 실패에도 `partial_wire`를 보존하며 입력 참조는 그 타입 값을 사용한다.
과거 중첩 기록에 wire가 없거나 마스킹·프로토콜 제한이 있으면 읽기는 유지하되 입력 재사용은 거절한다.
큰 `diagnostic.details`는 모델 표시 사본에서만 접고 원본은 `diagnostic_details_preview.read_args`로 보존한다.
`usage.model`은 현재 실행에서 관측한 모델 요청의 입력·출력·캐시 토큰과 호출별 모델·역할·선택 출처를 담는다.
캐시·추론은 입력·출력의 부분집합이며 총토큰에 다시 더하지 않는다. 미관측 요청·항목은 미상으로 남기고,
resume에서 영수증을 복원한 호출은 현재 비용으로 다시 합산하지 않는다. 전체 호출자의 작성·감독 비용은 별도다.
중간 도구의 warning은 `.items`만 반환해도 `execution_notes`에 위치와 함께 최대 20개·각 1000자로 표시하며 원문은 실행 증거에 보존한다.
check 성공·실패 모두 오류·경고를 본문에 보존하고 정보 가드는 `guards_ref.read_args`로 조회한다.
모델 변환자의 명시 schema는 런타임과 같은 필드 이름 해석을 정적 검사에도 사용한다. 자연어 타입 설명을 타입으로
추측하지 않으며 값은 Unknown이다. schema가 input_fields로 숨긴 원본 열을 덮어쓰는 충돌은 모델 호출 전에 거절하며, 동적 입력도 실행 입구에서 검사한다. `fields` 투영과 입력 필드 이름을 반영하고, inspect 모드는 원래 행 형을 유지한다.

실행 예산은 전체 프로그램에서 공유한다(기본 100만 계산 단계·1만 반복 행·함수 깊이 64).
판본 2 요청 메타데이터 `budget:{steps,rows}`는 각 최대 1,000만·10만의 양의 정수로 조정한다.
식·문장·내장 연산의 직접 소비 위치는 `usage.steps_by_span` 상위 20개에, 나머지는 `steps_other`에
기록하며 합은 전체 steps다. `usage.steps_by_line`은 같은 소비를 소스 줄로 합친 상위 10개다(한 줄의 람다가 여러 하위 노드로 흩어지는 것을 모은다). `usage.limits`는 적용 상한이다. check는 인자를 검증하지만 실행량 예측은 하지 않는다.
기본 총시간 제한은 없다. 호출자가 명시한 시간 예산과 개별 도구의 시간 제한은 유지한다.
경계에서 협력적으로 검사하며 이미 실행 중인 외부 프로세스를 즉시 중단했다고 가정하지 않는다.
취소 후 finally 정리는 최대 100단계·1초의 경계 예산이다. 외부 쓰기를 롤백했다고 표시하지 않는다.
실패한 병렬 작업은 신규 제출을 멈추고 이미 시작한 가지의 종료를 확인해 실제 성공 값·원래 인덱스·미처리 상태를 보존한다.

## 관용구와 저장

검사한 `[def:이름]($인자,...){...}`를 `[self:workflow]{op:"save",edition:2,code:...}`로 저장한다.
저장 파일은 `#!ibl edition=2` 헤더를 가진다. 호출은 `[fn:이름]{인자:값}`이다.
저장 관용구는 활성 판본 2 정의만 같은 호출 자리에서 사용한다. 구판 함수나 고정 참조를 자동으로 대체 함수에 연결하지 않는다. 반환 Record의 `.items` 등은 실제 계약을 확인해 다음 부품에 전달한다.

`self:script`는 등록된 id와 args를 직접 받는다. 기존 등록 스크립트를 호출하기 위해
workflow로 감쌀 필요가 없다. 기존 스크립트에는 원래 JSON 객체를 stdin으로 주고,
JSON stdout은 객체/목록/스칼라 전체를, 평문 stdout은 완전한 문자열을 반환한다.
실패·부분 원천 표지는 값과 별도로 전파한다. 새 `ibl-script/2` 등록의 명시 타입 계약도 유지한다.
스크립트가 `{items:[...],run:...}`를 반환했다면 `$s.items`, `$s.run`처럼 직접 읽는다.

등록 부품은 `self:script`의 목록·검색, `self:workflow`의 목록·상세로 찾고 함수 계약은
`describe`로 확인한다. 요청별 부품 후보의 설명·계약 자동주입은 하지 않는다.
함수 계약은 현재 의존성과 허용 노드로 다시 계산하며 저장 당시 계약을 최신 계약으로 소개하지 않는다.
등록 스크립트의 명시 계약은 같은 컴파일·실행 경계에서 검사한다. `보고서HTML`도 이 경계를 쓴다.
`ibl-script/2`는 값 밖 실행 봉투의 선택 `operation_outcome`(passed/failed)을 동기·분리·회원
실행에서 증거로 보존한다. 업무 값 내부 동명 필드는 해석하지 않으며 pending/unknown을 합격으로
바꾸지 않는다. PC·Android 관용구는 오류를 상태값으로 돌려줄 때 원 오류와 구조화 복구 지시를
보존한다. [조합 가이드](../guides/ibl_composition.md)의 완료 의미를 따른다.

## 작성 환경과 과거 기록

AI의 execute_ibl 도구는 새 요청을 판본 2로 작성한다. 저장 원문의 `edition`과 헤더는
실행 자격과 역사 해석을 구분하는 메타데이터다. 구판 HTTP 호출·스케줄·저장 프로그램은 실행하지 않는다.
API를 직접 사용하는 새 프로그램은 `#!ibl edition=2` 헤더를 넣어 실행 의미를 고정한다.
구문 오류를 이유로 다른 문법으로 재실행하지 않는다. 기존 저장 원문의 분석이 필요하면
`docs/compatibility/ibl_legacy_language.md`를 읽는다. 작성 교재는 이 문서 하나다.

### 과제 병렬 계약 개정 (2026-10-22)

`&`·`each.parallel`의 문법·값 순서는 유지하며 중첩 실행도 남는 슬롯을 빌린다.
`others:delegate`의 `scope:task`(request_id 필수)는 독립 과제 세션을 접수한다.
한 실행은 task_ref, 후속 맥락은 worker_ref로 구별한다. `self:task op:steer`는 지원하는
자식에 부모 에이전트의 지시를 전달하며 사용자 지시나 수리 승인이 되지 않는다.
`self:workspace op:collaborate`는 기존 패키지 계약의 확장이다.
기능어 계약의 개정이며 표준 노드 집합은 변경하지 않는다. 구현·제한은
[병렬 협업 설계](../../docs/IBL_PARALLEL_EXECUTION_DESIGN_2026_10_22.md#12-2026-10-22-구현),
작성 예시는 [통신](communication.md#과제별-병렬-실행과-후속)을 따른다.

## 언어의 경계 — 표준과 사전 (헌법 조항)

브라우저 / HTML / 사용자의 HTML 파일이 서로 다른 것이듯, **하네스 / IBL 표준 / 개인 사전**은 서로 다른 층이며 섞이지 않는다. 이 구분이 두 이동성을 만든다: 다른 사용자는 같은 IBL 위에 자기 어휘를 가질 수 있고(어휘와 그에 키잉된 축적물 — 관용구·얼린 스크립트·가이드 — 은 사람을 따라감), 하네스(모델·에이전트 러너)는 갈아끼워도 언어와 축적물은 무사하다. (선행 대조군: **SQL** — 방언(사전 차이)이 심한 채로도 명세가 퍼져 이겼다. 표준 코어가 가치의 대부분을 나르면 사전 간극은 치명상이 아니다. 단, 이 명제는 측정 가능해야 한다 — "문법+기능어 코어만으로 가치의 몇 할이 나가는가"를 실행 기록에서 셀 수 있다. 반대 방향의 주의: 퍼지는 것은 *언어*이지 *프로그램*이 아니다 — 개인 사전은 수출되지 않으므로 프로그램 이식성은 목표가 아니고, 몸 사이 간극은 번역이 아니라 부탁(`[others:ask]`, 상호운용)으로 건넌다.)

**IBL 표준** — 모든 IndieBiz 인스턴스가 공유하는 문법·기능어 코어와 개인 사전의 경계:

1. **문법**: 이 문서 앞부분의 값·식·명시 인자 함수·분기·반복·조합 계약이다. 문법 개정은 컴파일러·실행기·검사·주 교재를 함께 갱신한다.
   객체·목록의 호출 허용도 이 문법의 개정이며 특정 사전 이름에 의존하지 않는다. 기능어 코어 노드 집합은 유지한다.
2. **기능어 코어**: `self`·`others`·`table` 중 `always_on: true`로 선언된 어휘다. `STANDARD_CORE_NODES`와 사전 원천이 같은 경계를 나타낸다.
   2026-12-17 개정으로 사람에게 프로그램의 입력을 요청하는 `[self:ask_user]`를 기능어에 포함한다. 노드 집합과 실행 중단 사유는 유지한다. 사람의 값은 변경 권한을 부여하지 않는다.
   외부 실행 공급자의 불투명 ForeignRef는 공통 값 경계다. Python 이름·객체 해소·자료 코덱은 사전 공급자가 소유하며 파서에 넣지 않는다.
3. **개인 사전**: 내용어는 데이터로 추가·제거한다. 어휘 이름을 파서·엔진의 문법 분기에 넣지 않는다. 어댑터 계약이 값·효과·권한·결과 경계를 선언한다.

기존 도구의 `{items:[...]}`는 그 도구의 반환 계약이다. 언어 전체의 값은 List·Record·Text·Number·Bool·null·Unit·Result·ForeignRef이며, 모든 결과를 items 봉투로 강제하지 않는다. 파이프는 선언된 입력 자리에 값을 전달한다. 외부 실행 증거는 값과 함께 보존한다.

이전 문법 개정 이력과 저장 원문의 치환·통화 규칙은 [호환성 명세](../../docs/compatibility/ibl_legacy_system.md)에 보존한다. 새 프로그램의 작성 규칙은 앞의 본문이다.

### 사전은 몸마다 다르다 — 물리 분리와 몸 사이 소통 (부속 조항, 2026-07-22)

한 사람이 여러 몸(맥·폰·낯선 PC)을 쓰면 **사전도 몸마다 다르다**. 각 몸은 기본 사전과 그 몸에 들인 부품의 사전을 합친 뒤 활성 원장에 따라 실행할 낱말을 고른다. 선반에만 있는 묶음은 설치해야 이 사전에 들어온다. [기본판과 몸에 들인 부품](packages.md#기본판과-몸에-들인-부품)

- **물리 분리**: 로더가 설치된 패키지의 어휘만 싣고(폰 번들은 빌드 시점에 물리 필터), 카탈로그(`build_environment`)와 관용구 소개(`code_is_own`)가 **소유-필터**를 지난다. 원칙은 한 줄 — **남의 어휘를 싣지 않는다**(미지의 어휘는 남의 것으로 판정).
- **명함(capability card)**: `GET /nodes/card` — 레지스트리에서 파생한 desc-프로젝션(표준 코어 제외, params 미포함, 몸-인식 필터, `dictionary_hash`). 이웃 몸 등록 시 상호 자동 교환·캐시. 프롬프트 냄새는 ~70토큰/몸.
- **부탁(ask)**: `[others:ask]{to, message}` → `POST /nodes/ask`. **상대의 액션 이름을 흉내 내지 않는다** — 자연어로 부탁하면 받는 몸이 *자기 사전*으로 컴파일→실행→통화로 회신하고(1회 자가교정), 자기 어휘 밖이면 정직하게 거절한다. 컴파일러는 사전-동봉 경량 모델이고, 그 수단이 없으면 조종실 번역기로 넘긴다.
- **`delegate` 와의 구별**: `[others:delegate]`=**인격**(에이전트)에게 일을 맡김 / `[others:ask]`=**몸**에게 능력을 부탁함.
- **특권 배관 금지**: 몸 사이에 전용 RPC·공유 레지스트리 같은 특권 통로를 두지 않는다. 특별함은 배관이 아니라 **이웃 등급**(`body_trust`)이며, 폰-맥도 "최고 레벨 이웃"일 뿐이다.

### 표현 언어의 층위 (부속 조항, 2026-07-03)

IBL(실행 언어) 위에 표현을 맡는 언어가 두 부류 더 있고, 셋은 섞이지 않는다. 판별축은 **파이프를 타는가**:

1. **페이로드 IR** — 파이프 안을 데이터로 흐르는 산출물 기술 언어: 문서 IR(blocks), 슬라이드 IR(slides), 차트 스펙(chart_type·bands·Plotly spec). 각각 특정 액션의 파라미터 계약이며 emitter가 소비해 산출물이 된다. 규율: 표준 외부 언어와 동형인 구간(문서 IR↔Markdown, 차트↔Plotly figure JSON)은 변환자로 왕복 가능하게 유지 — 언제든 표준 쪽으로 접을 수 있는 상태가 목표.
2. **표면 언어(`app:` 뷰 어휘)** — 파이프 밖에서 표면(계기)이 읽는 선언: 뷰 프리미티브·form 필드·뷰-이벤트. 렌더링 언어가 아니라 **통화↔액션 바인딩 언어**다(외부 표준이 존재하지 않는 유일한 층 — 픽셀·문서·차트는 전부 표준어에 위임돼 있다). 표현력 경쟁은 이 언어의 종목이 아니다(그건 escape=React·HTML 표준어의 일). 이 언어의 존재 이유는 {0토큰 표면 · 결정론(주권) · 저술 시점 검증 · 경량 모델 저술 가능}.

**표면 언어의 표준/사전 경계**: 어휘 집합과 해석기 — `build_ibl_nodes.py`의 `APP_VIEW_TYPES`·`APP_FORM_FIELD_TYPES`·`APP_VIEW_EVENTS` 선언 + 렌더러 2곳(`GenericInstrument.tsx`/`api_launcher_web.py`) + `validate_app_blocks` — 은 **표준**(본체 코드, 기본 설치)이다. 패키지는 뷰 단어를 추가할 수 없다(리트머스). `app:` 블록(어휘의 *사용*)은 **사전**(패키지 yaml·`data/instruments/` 데이터)이다.

**뷰 어휘 승격 기준(4)** — 새 뷰 단어는 전부 만족할 때만:
1. 기존 escape(bespoke 컴포넌트) 하나 이상을 은퇴시킨다 — 계기 하나의 미감은 사유가 아님(투기적 승격 금지)
2. 통화(items/blocks)를 소비한다
3. 3표면(데스크탑·원격·폰) 투영이 모두 의미 있다
4. 데이터-패턴/상호작용 계약이다 — **레이아웃·스타일(간격·색·열 배치)을 기술하기 시작하면 거부**. 그건 HTML 재발명의 냄새 = 정지 신호, escape로 보낸다. (UI 원자는 유한한 닫힌 부류라 이 어휘는 점근 수렴해야 정상 — escape 수가 다시 늘면 어휘 부족이 아니라 애초에 어휘로 풀 문제가 아니었는지부터 의심.)

**변경 = 언어 개정**: 뷰 단어의 추가·제거는 렌더러 2곳+검증자+문서 2곳(이 문서 "앱 표면 노출" 절 · `new_action_checklist.md`)을 함께 바꾸는 행위다. **집행**: 빌드의 **뷰-어휘 문서-동기 가드**가 두 문서의 어휘 줄("view 프리미티브 N종: …" / "form 필드 N종: …")을 코드 선언과 대조해 어긋나면 차단.

### 명사의 자리 — 몸의 명사는 코드에, 세계의 명사는 데이터에 (부속 조항, 2026-08-06)

이 시스템이 하드코딩하는 명사는 **몸의 명사**뿐이다 — 6개 노드(감각·자기·손발·타자·생성·표)와 액션 어휘, 즉 *작용의 거처*. **세계의 명사** — 사람·장소·사물·관계, "세계가 이런 곳이다"라는 앎 — 는 어떤 경우에도 코드·표준 쪽으로 넘어오지 않고, 오직 데이터(개인 사전·기억)에 **반증 가능한 퇴적물**로만 존재한다.

- **선행 명사 스키마 금지**: 팔란티어식 Object Type·프라이머리 키·링크 타입 — 세계를 미리 명사로 모델링하고 데이터를 부어 넣는 방향 — 을 만들지 않는다. 스키마 명사는 "구축은 일회성, 조정은 상시"의 유지보수를 낳는다. 조직은 합의를 사기 위해 그 비용을 지불하지만, 주권자가 하나인 개인의 몸은 면제받는다 — **명사가 무료로 틀릴 수 있다는 것**이 이 형태의 해자다.
- **세계상 저장의 원리**: 세 기억이 이미 독립적으로 공유하는 규율을 따른다 — **시스템이 판정하지 않고 증거를 노출한다**(포식기억: `conf`·`evidence_status`·`provisional`·surface, `freshness`는 호환 표지 / 심층메모리: 타임스탬프 동반 회상 / 관용구: 판본별 실적 표시). 명사·관계가 새로 필요해지면 빈도가 증명했을 때(결정화 사다리 — 되풀이된 문장→관용구→워크플로→가이드; 관용구 = 명시 인자·반환을 가진 재사용 함수, 문법 개정 없이 기억 단위만 더한 층, 정본 `docs/IBL_IDIOM_TIER_HANDOFF.md`) 데이터로만 추가하고, 반드시 반증 가능하게 — 신뢰도·부패 노출·폐기 사유를 달아서.
- **근거**: 지각은 수동 수용이 아니라 능동 구성이다(예측처리). 몸은 고정되고 세계는 유동한다 — 감각 양식은 진화가 고정했고 그 위의 객체는 학습이 임시로 만든다. 이 조항은 "표준과 사전" 경계의 명사판이다: 동사의 문법이 표준이고 내용어가 사전이듯, **명사에서는 몸이 표준이고 세계가 사전이다.**

**명사의 문법은 표준에, 명사의 내용은 사전에 (2026-12 개정).** 표준은 명사를 정의하고 역할로 결합하는 형식만 갖는다. 어떤 명사가 있는지, 무엇을 읽는지, 무엇과 이어지는지는 개인 사전의 자료다. 명사는 값이 아니라 정의를 가리키며, 답에는 읽은 때와 완전성과 근거가 따른다. 원천이나 실제 필요 없이 미리 채운 명사 체계는 만들지 않는다. 표준이 아는 이름은 `[noun:이름]`·`[suppose:…]`와 함수 여섯(`thing`·`every`·`atleast`·`none`·`through`·`why`)뿐이다. 설계 정본은 `docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md`, 쓰는 법은 `data/guides/ibl_nouns.md`.

- **노출**(2026-12-22 사용자 판정으로 개정): 명사도 §7.5의 두 층을 따른다. 어느 일에서나 쓰는 것으로 고른 명사(`introduced.json`의 `nouns`)와 지금 프로젝트의 명사만 계획·실행·회원 안내의 `<ibl_nouns>`에 싣는다. 특정 업무의 명사는 그 업무의 가이드·기억 지도가 이름을 댄다. 저장만으로는 상시 사전에 오르지 않으며 저장 결과의 `exposure`가 그렇게 알린다. 선정은 `register_idiom.py --promote/--demote noun:이름`이다. 실린 이름은 자리가 모자라도 빼지 않고 설명, 보통 인자 순으로 줄인다.
- **원천**: 동사는 `yields`로 결과의 어느 칸이 어느 명사인지 선언하고, 등록 스크립트는 등록부의 `yields`로 선언한다. `thing_args`는 동사가 받는 사물의 종류다. 동사가 낸 명사 칸도 명사를 부른 답과 같은 명사값이다. 웹 주소·파일의 목록을 내는 동사는 새 명사 없이 `.웹문서`·`.파일` 칸을 낸다. 이름은 식별자를 대신하지 못한다.
- **섞인 종류**(2026-12-22 개정, `docs/IBL_THING_JOIN_DESIGN_2026_12_22.md`): 역할에 종류가 섞인 묶음이 오면 빼도 거짓이 생기지 않는 자리에서만 뺀다. "하나라도"와 `atleast`는 맞는 것만 묻고 `source_complete:false`와 `left_out`(뺀 종류와 수)으로 알린다. `every`·`none`·`through`, 맞는 것이 하나도 없을 때, 동사의 인자는 거절한다.
- **표기**: 한 종류의 식별자 표기는 그 종류를 받는 동사의 `thing_args`에 `form: url|path`로 한 번 선언한다(빌더가 둘이면 거절). `path`는 절대경로, `url`은 `#` 뒤를 뗀 주소다. 표기가 달라 0건이 되는 일을 막는다.
- **본문 없는 명사**(2026-12-22 개정, `docs/IBL_OPEN_NOUN_DESIGN_2026_12_22.md`): 재는 법이 정해지지 않은 개념은 본문 대신 계약에 `뜻`과 `미정`을 적어 정의한다 — `[noun:이름]($역할:"종류"=null):{뜻:"…",미정:["…"]}`. 다른 정의에서 쓸 수 있고 검사도 같다. 부르면 `status:"undecided"`로 멈추며 `??`·`catch`에 잡히지 않는다(지어낸 답이 되지 않게). `suppose`로 행을 넣으면 계산되고 답에 `assumed`가 붙으며, 그 답에서 나온 값·조건의 쓰기는 `ASSUMED_EFFECT`로 거절한다. 본문 채우기는 같은 이름의 개정이고, 미정인 점이 사라지는 저장은 `reason`을 요구한다. **본문이 있다 = 정해졌다**이므로 본문과 `미정`은 함께 적지 못한다.
- **기간**(2026-12-23 개정, `docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md` §13): 때가 있는 행은 `날짜` 열을 둔다. 그런 명사는 정의에 인자가 없어도 `부터`(그날 포함)·`까지`(그날 제외)로 물을 수 있고, 거르는 일은 엔진이 한다. 정의가 같은 이름을 선언하는 것은 원천에서 덜 읽기 위해서다. 날짜를 모르는 행은 빼고 `left_out`과 `source_complete:false`로 알린다. `날짜`가 없는 명사에는 `NO_DATE`로 거절한다.
- **관측**: 동사가 내놓은 명사의 행은 관측 원장(`data/noun_observations.db`)에 한 번씩 남아 같은 것의 확인과 `known_at`의 근거가 된다. 회원의 것은 그 회원의 폴더에 있다.
- **물은 번호와 원천의 번호**(2026-12-22): 동사는 `asks`로 받은 식별자를 원천이 무엇으로 알아보았는지 결과의 `identified: {인자: {물은 글자: 원천의 식별자 | null}}`로 말한다(물은 그대로 나온 것과 확인하지 못한 것은 적지 않고, `null`은 원천에 없다는 뜻이다). 몸은 이를 관측 원장에 표기로 적고, 다음 물음·비교(`==`·`in`·한정·차집합·근거)에서 한 사물로 본다. 표기는 `same`의 확인과 다르다 — 다른 번호가 아니라 같은 번호의 다른 글씨다. 알아보지 못한 대상이 있으면 결과에 `not_found`가 실리고 `source_complete`는 false다.
- **이름 제안**(2026-12-22): 같은 명사 결합이 서로 다른 일 세 건 이상에서 되풀이되면 되돌아보기의 입력에 그 사실을 놓는다. 이름을 제안할지는 의식이, 저장할지는 실행자가 정한다. 한 번 놓은 것은 두 배로 되풀이될 때까지 다시 놓지 않는다(`backend/ibl/noun_recurrence.py`).
- **같음과 다름**(2026-12-22 개정, `docs/IBL_SAME_APART_DESIGN_2026_12_22.md`): `[self:workflow]{op:"same"}`은 두 식별자가 하나라는 확인을 적고, `apart`를 함께 주면 한 식별자를 다른 이가 함께 쓴다는 확인(동명이인)을 적는다. 관측은 고치지 않고 읽을 때 먼저 가르고 그다음 잇는다. 사람이 되돌린 이음을 원천이 다시 잇지 못한다. 명사를 거치지 않고 읽은 원천 행에 이 확인이 걸리면 결과의 `confirmed`가 알린다.
- **범위**: 프로그램 안 → 프로젝트 → 개인 순으로 찾되, 저장된 본문은 저장된 범위에서 찾는다. 회원은 자기 원장과 주인이 `members:true`로 연 정의만 보며 본문은 회원의 권한으로 돈다.

---

## IBL 설계 철학 — 어휘와 가능성의 공간

> IBL을 개선할 때(액션 추가/삭제/통합, 관용구 등록, 패키지 설계) **이 문서를 먼저 읽어라.**
> "어휘를 *얼마나* 만드느냐"가 아니라 "**무엇을 위해, 언제** 만드느냐"가 핵심이다.

## 핵심 명제

**목표는 어휘의 크기가 아니라, 최소 비용으로 *실질적으로 접근 가능해지는 가능성의 공간*을 최대화하는 것이다.**

파이썬 코드로 바닥부터 짜든, IBL 조합으로 처리하든, 새 액션을 만들든 — 유일한 질문은
"이것이 닿을 수 있는 세계를 얼마나 넓히는가, 어떤 비용으로?"이다.

---

## 0. 출발점 — 주어가 있는 언어 (2026-12-23)

IBL은 식과 계산 모음을 파이썬에서 통째로 받았지만(앞의 '식은 파이썬처럼 쓴다') 파이썬의 확장이 아니다. 까닭은 출발점에 있다. IBL은 하네스 안에서 AI 모델이 쓰는 언어이고, 하네스와 모델은 처음부터 신경으로 이어진 몸과 뇌로 이해되었다([비전](vision.md)의 '몸·신경계·언어는 하나다'). 보편 언어에는 이 자리가 없다.

- **보편 언어는 주어를 지운 언어다.** 수학의 문장은 누가·언제·어디서 말해도 같은 뜻이도록 만든 것이고, 프로그래밍 언어는 그 위에 섰다. 보편성은 맥락 독립의 다른 이름이다. 지워진 주어는 사라지지 않고 언어 밖(환경 변수·설정 파일·계정·열쇠)으로 밀려났다. IBL의 어휘는 그 밖에 있던 것을 낱말로 들인 것이다(§3).
- **IBL의 문장에는 주어가 있다.** 문장은 늘 어느 몸에서, 어느 주인을 위해 말해진다. 그래서 인칭(`self`·`others`)이 기능어 코어에 있고, 같은 문장의 뜻이 몸마다 다를 수 있으며(지표어 감각, 몸마다 다른 사전), 프로그램 이식성은 목표가 아니다('언어의 경계'). 주어는 모델이 아니라 주인의 몸이다. 가치는 주인에게서 오고 모델은 그 자리에서 판단한다.
- **계산에는 주어가 없다 — 그래서 빌린다.** 2+2는 누가 말해도 4다. "계산하는 말은 파이썬에서, 세계를 다루는 말(명사·출처·미확인·재개·병렬·권한)은 IBL이"라는 선은 주어가 없어도 되는 말과 있어야 하는 말의 선이다. IBL에 남은 것은 모두 아는 자·행하는 자의 속성이다 — 어디서 알았는가, 모르는 것과 없는 것의 구별, 행위가 시간을 건너 이어지는 것, 누구의 몸인가. 파이썬에서 새 표기를 받을지 가를 때도 이 선을 쓴다.
- **판단하는 자의 언어는 과학의 언어와 목적이 다르다.** 과학은 주체 없는 기술을 추구하고, 그래서 가치와 무관하다 — 사람의 과학과 잠자리의 과학은 같아야 한다. 그러나 무엇을 할지 정하는 일은 누구를 위한 것인지 없이는 성립하지 않는다. 사람의 언어로 배운 모델이 판단에 쓰는 언어가 주어를 지운다고 더 합리적이 되지는 않는다. 단, 주어를 둔다고 사실이 주관이 되는 것은 아니다. 출처·미확인·완전성 표지는 가치가 아니라 앎의 상태이고, 몸이 보고하는 사실은 여전히 반증 가능한 데이터다('명사의 자리').
- **어휘는 주체의 처지를 적은 지도다.** 어휘의 상당수는 행동 주체와 환경 사이의 연결을 가리킨다(`table`과 식은 예외다 — 연결이 아니라 그 안의 이동, §4.6). 그래서 이 언어로 하는 분석은 "일반적으로 가능한가"가 아니라 "이 주체에게 지금 무엇이 가능한가"가 된다. 낱말이 가리키는 가능성은 논리적 가능성이 아니라 설정되고 작동이 확인된 연결이다 — "셸이 있으니 무엇이든 닿는다"는 누구의 것도 아닌 가능성을 말한 것이다. 보편 언어에서는 모든 것이 원리상 가능해 빠진 낱말이라는 것이 없지만, 연결의 어휘에서는 일이 요구하는 것과 사전에 있는 것 사이의 틈이 빈자리로 보인다.
- **몸의 명사가 먼저 있었다.** 노드와 op를 가진 액션 이름은 명사가 문법에 들어오기 전부터 명사 구실을 했다 — `limbs:youtube{op:"play"}`에서 동사는 op이고 액션 이름은 대상이다(§4.5의 굴절, §4.6). 신경의 어휘가 주소인 것과 같다. 2026-12에 들어온 명사는 자리가 다르다: 부르는 자리가 아니라 흐르는 값의 자리에 선 세계의 명사다('명사의 자리').

**무엇이 남고 무엇이 고른 것인가.** 다른 사람은 이 언어를 다르게 구성할 수 있다. 노드를 가르는 방식, `[node:action]{}` 표기, op 묶음, 연산자의 모양은 IBL이 고른 것이다. 어느 구성에서든 남아야 하는 것은 넷이다 — 어휘가 한 몸의 유한한 목록일 것, 값이 앎의 상태를 달고 다닐 것, 표준과 개인 사전이 나뉠 것, 행위가 시간을 건너 이어질 것. 가장 좋은 언어가 IBL이 아닐 수는 있어도 파이썬은 아니다. 표기는 파이썬에 더 가까워질 수 있다. 그래도 문장의 뜻을 정하는 계약이 주체와 그 연결에 관한 것인 한 파이썬의 확장이 아니다. 연결을 라이브러리로 감쌀 수는 있지만, 그때 언어는 그것이 연결인지 계산인지 모른다.

---

## 1. 힘은 어휘 크기가 아니라 *조합*에서 나온다

람다 대수(구성 요소 3개)와 SKI 조합자(2개)는 튜링 완전하다 — 계산 가능한 무엇이든 한다.
**표현력은 어휘의 *크기*에 저장된 적이 없다. *조합*으로 풀려나온다.**

- 잘 고른 소수 프리미티브 + 풍부한 조합 = **생성 문법**(무한). → 언어
- 많은 프리미티브 + 빈약한 조합 = **납작한 룩업 테이블**(크지만 유한). → 사전

IBL의 진짜 엔진은 액션 목록이 아니라 `>>`(순차) `&`(병렬 — 괄호 분기 `(B >> C)` 로 분기별 전처리) `??`(폴백) `;`(독립 문장)
`$변수`(값 바인딩), 명시 인자 함수, `[if:]`/`[case:]`(분기), `[table:each]`(전건 적용)를 조합한다.
연산자의 값 전달·반환 규칙은 앞의 명세와 같다. 목록 전체를 다른 도구에 줄 때는
`[도구]{인자:$목록}`으로 전달하고, 각 행마다 실행할 때는 each를 쓴다. 문자열 보간·자동 봉투 해제로 두 경우를 혼동하지 않는다.

**142 × 조합 × 외부 어휘 = 사실상 무한.** 더 많은 단어 ≠ 더 강한 언어.

> **조합의 병목은 낱말 수가 아니라 문형 수다** (2026-08-15 코퍼스 전수 실측): 파이프 포함 문장
> 7%·평균 길이 2.45·150 중 68개는 한 번도 조합된 적 없음. 미조합의 다수가 `others:`(발신)와
> `self:` 원장·시간·기억이었는데, 원인은 **항목 단위 적용이 없어서**였다 — 목록을 통째로 싱크에
> 넘기는 문장은 말이 안 되니 AI 가 아예 싱크를 못 붙이고 "가져와서 정리해 사람에게" 2단에서
> 멈췄다. `[table:each]` 는 그 한 조각이다. 정본: `docs/HIGHER_ORDER_SENTENCE_DESIGN.md`

## 2. 그러나 파이썬(보편 언어)만으론 부족하다 — 최적점은 *움직인다*

> 이 절의 '고도'는 조합의 길이와 취약성만 본 것이다. 파이썬과 IBL이 한 축 위의 높낮이로 갈리지 않는 까닭은 §0에 있다.

보편성(computability) ≠ 복잡한 일을 위한 힘. 파이썬은 *낮고 보편적인 고도*에 있어,
복잡한 일은 길고 깨지기 쉬운 from-scratch 표현이 된다(중간에 반드시 오류가 난다).
**어휘는 고도(altitude)를 올린다.** 그래서 어휘는 늘려야 하되 — 폭증은 해롭다. 균형이다.

규칙: **요구되는 고도에 맞춰 최소로. 그 요구 고도는 일이 복잡해질수록 올라간다.**
("가능한 한 작게, 그러나 일이 요구하는 것보다 작지는 않게.")

| 실패 모드 | 증상 |
|---|---|
| **과소 어휘**(파이썬만) | 보편적이나 복잡한 게 다 길고 취약 |
| **과잉 어휘**(폭증) | 못 배우고, 납작하고, 조합성·유연성 상실. **언어 안의 도구 폭증** |

**어휘 필요량 = 복잡성의 깊이 × 도메인의 특수성.** indiebizOS는 둘 다 높다(한 사람의 삶을 깊이).
그래서 어휘 생성은 야망에 내재된 일이다 — 일반 하네스가 어휘를 피할 수 있는 건 더 얕게 겨냥하기 때문.

## 3. 액션은 *논리*가 아니라 *접근*을 캡슐화한다 (가장 깊은 이유)

파이썬 추상화는 압축된 논리일 뿐 — 그게 하는 건 날것의 코드도 한다.
하지만 `[sense:realty]{op: "query"}`가 캡슐화하는 건 **국토부 API 키**, CCTV 액션은 **물리적 카메라**다.
**아무리 코딩을 잘해도 갖지 않은 키를, 소유하지 않은 하드웨어를 지능으로 만들어낼 수 없다.**

→ **가능성은 *논리*가 아니라 *접근(access)*으로 열린다.** 접근(키·계정·기기·통합)은 환원 불가능하게 개인적.
- **접근 프리미티브 = 가능성 공간에 *차원을 추가*한다.**
- **조합(코드/IBL 연산자) = 기존 차원 안에서 *움직인다*.**

## 4. 언제 새 액션(단어)을 만드는가 — 판단 기준

> **새 단어를 만들어라 IFF (a) 기존 어휘로 표현이 *비싸거나 불가능*하고, (b) 모양이 *안정적*이라 굳혀도 유연성을 잃지 않을 때.**

| 후보 | (a) 비싼가 | (b) 안정적인가 | 판단 |
|---|---|---|---|
| 접근 프리미티브(키·하드웨어) | ✅ 조합 불가 | ✅ 호출 모양 불변 | **무조건 어휘화** |
| 기존 단어로 간단히 되는 것 | ❌ | — | **만들지 마라** (이미 쌈) |
| 복잡하지만 *계속 변하는* 조합 | ✅ | ❌ | **굳히지 마라** (유연한 조합/코드로) |
| 길고 깨지기 쉬운 *고정* 조합 | ✅ | ✅ | 어휘화 가치 있음(신뢰성 압축) |

**트리거는 *빈도*가 아니다.** 자주 쓰여도 기존 단어로 간단하면 만들지 마라. 빈도는 오해를 부르는 대리변수다.

### 마찰 신호 (실전 감지법)
모델이 내놓은 *해법의 모양*을 보라:
- **짧은 기존-단어 조합** → 만들지 마라(고도가 맞다).
- **길고 깨지기 쉬운 조합 / raw 코드로 떨어짐 / 새 접근이 필요했음** → 후보(기존 어휘가 부족했다는 증거).

## 4.5 일단 만들기로 했다면 — 이름 짓는 법 (명명 헌법)

§4가 *만들지 말지*라면 여기는 *어떻게 부를지*다. 이름이 어휘의 사용성을 좌우한다 — 인간이 읽고 쓸 만큼 단순하면 LLM도 더 잘 쓴다(LLM은 인간 데이터를 학습하니까). 그래서 어휘 정리가 IBL 개선의 핵심이다.

1. **보편성-길이 반비례** (기준은 빈도가 아니라 *보편성*): 보편적 능력은 짧은 단독어(`read`/`search`/`time`) — 흔히 떠올리는 그 의미라서 보편어를 점유할 자격이 있다. 특수 분야 능력은 이름에 "언제 쓰는지"를 담아 자기설명적으로, **길어져도 정상**.
2. **변형은 op로 (굴절)**: 한 능력의 여러 변종은 독립 어휘로 난립시키지 말고 **한 어휘 + op**로. 자연어의 단어 활용/변형과 같다. (kr_price·us_price·price → `[sense:stock]{op}`)
3. **한 단어 = 한 개념 (과통합 경계)**: op는 굴절이지 잡동사니가 아니다. 무관한 능력을 한 이름에 op로 우겨넣으면 (특히 수동 작성을) 오히려 해친다. 도메인이 드러나는 소수의 명료한 액션 + 타이트한 op.
4. **특수보다 보편 우선**: §4의 "기존 단어로 되면 만들지 마라"의 따름정리 — 이미 있는 *특수* 액션도 보편 액션이 *같은 접근*을 제공하면 보편으로 흡수하고 특수를 쳐낸다. (출력이 비슷해도 접근이 다르면 별개.)
5. **land-grab 금지**: 보편어(`price`·`news`)는 보편 동작에만. 분야 액션이 보편어를 점유하면 인간이 못 맞힌다 — 분야가 이름에 드러나야.

> 이름을 바꾸는 정리(rename)는 *방출/교재 표면(meta.yaml·프롬프트·tool.json·운영데이터)을 모두 새 이름으로 옮긴 뒤* 옛 이름 별칭을 **은퇴**시켜 단일 어휘를 유지한다. 영구 별칭은 모순을 쌓는 임시방편이다.

## 4.6 몸-노드는 *열린 계급*, 통화 변환자는 *닫힌 계급* — 그래서 별도 `table` 노드

5개 몸-노드(sense·self·limbs·others·engines)는 **에이전트가 세계와 맺는 관계(작용의 거처)**로 가른다 — 지각/내 자원/세계에 작용/소통/생산. 다섯 모두 *데이터 평면 바깥의 무언가*를 건드린다. 이건 **열린 계급**(내용어)의 분류다: 도메인마다 무한히 자라는 명사들(`sense:price`, `self:photo`…). (선행 대조군: **PowerShell** — 동사는 승인 목록으로 닫았는데 명사를 안 닫아 cmdlet 수천 개로 폭증했다. IBL의 처방은 반대다: 데이터는 공통 값 체계로 조합하고, 열린 계급은 sublinear 성장 규율 + 반-어휘-증식("아니오, `[self:script]` 로 얼려라")로 다스린다. 새 액션마다 물을 질문: 새 동사인가, *명사가 동사 자리에 앉은 것*인가 — HTTP 의 `POST /doAction` 이 후자의 실물이다.)

그런데 **통화 변환자·emitter**(filter·sort·take·select·rename·flatten·dedup·groupby·join·union·merge + chart·spreadsheet·document·structure)는 다르다. 통화→통화 순수·무상태 — 세계의 *어디도* 안 건드리고 통화 평면 *안*에서만 계산하거나 산출물로 방출한다. 이건 **닫힌 계급**(기능어)이다: 고정된 대수, 새 도메인이 생겨도 안 늘어남. 언어로 치면 몸-노드 액션=명사/동사, 변환자=전치사/접속사. 파이프 문법(`>>`·`&`·`??`)과 같은 *계급*이고, 인자를 들어야 해서(`filter where …`) 어휘화됐을 뿐 — **문법에 가깝다**(build script가 이미 "순수 superstructure, IBL 문법, 몸 무관"이라 부른다).

**원리**: 열린 계급을 담으려 만든 분류함(5 도메인)에 닫힌 계급은 구조적으로 안 들어간다. 초기엔 변환자를 engines에 *실용적 셋방*으로 얹어 두고 "이름 이전은 비싸니 `group: transform` 태그로만 계급을 드러내자"고 판단했으나(아래 옛 교훈), **2026-06-30 신규 `table` 노드로 분리**하며 태그-only 방침을 개정했다. 결정적 동기는 **노드 on/off**다: 무거운 engines(미디어 생성)를 꺼도 가벼운 통화 문법은 살아야 하는데, 태그만으론 그 켜고/끔 경계를 못 그린다. 그래서 닫힌 계급이 *자기 노드*를 갖고, engines는 **순수 미디어 생성**만 남았다.

**그래서 어떻게 다루나** — 이제 `table` 노드가 계급의 거처다:
- `table` 노드(17 액션: 변환자 11 + emitter 4 + 고차 each·reduce 2)는 **기능어 코어**로 `always_on: true`다(`self`·`others`와 함께). 어떤 노드 선별에서도 꺼지지 않아 파이프라인이 항상 산다. (헌법: 위 "언어의 경계 — 표준과 사전" 조항)
- 계약을 `--check`가 강제한다(`validate_transform_contract`): `scope: workspace`(무프로젝트 파이프서도 동작) + `runs_on: anywhere`(통화는 몸 무관). 새 변환자가 계약을 빠뜨리면 *침묵-실패 재발* 대신 빌드가 막는다.
- 미래의 통화 연산자(`window`·`pivot`·`flatten`…)도 `table` 노드·같은 계약. 닫힌 계급은 *자기 노드로 드러나되* 5-몸 척추는 *열린 계급 전용*으로 깨끗이 유지된다.

### 원샷 AI 낱말 — 통화 대수의 세 자리 (2026-08-19, ai-ops 패키지)

원샷 AI 호출(개발 관행에서 결정론 배관의 의미론적 이음매를 잇던 그 함수)을 **파이프 시민**으로 승격했다. 낱말 수 = 타입 시그니처 수(자리마다 하나, 의미는 `instruction` 지시문이 나른다):

| 자리 | 낱말 | 형태 |
|---|---|---|
| 입구 | `[self:struct]{file\|text, schema}` | 비정형 → items 구조화 (grounded=원문 발췌 결정론 대조) |
| 중간 | `[table:ai]{instruction}` | items → items 의미 변환 (filter/sort 의 의미론적 형제) |
| 출구 | `[table:brief]{instruction}` | items → 산문 종합 (message=산문 정본 → write 싱크) |

계약: 모델=**기어 실행 축**(경량 `self:ask` 와 별개 — 새 의미 판단은 EXECUTE=본격 논리와 동류) · JSON 검증+재시도 1회+정직 실패 · 행 수 신고(rows_in/out) · `_ai` provenance · 집합 단위 1호출(0행=호출 생략+빈손 성공, 통화 없음=거절) · `ai_call: true` 플래그로 dry-run 고지+포털 대여 기본 거부. 규칙으로 적을 수 있으면 filter/sort 가 먼저다. 상세 = `data/guides/ai_words.md`, 정본 설계 = `docs/ONESHOT_VOCAB_DESIGN.md`.

`table:ai`의 선택 인자 `input_fields`는 모델 입력 열만 좁히며 숨긴 원본은 코드에 보존한다.
`preserve_rows:true`는 색인 전수·중복 검증 후 입력 순서로 병합한다. `fields`는 여전히 출력 투영이다.
행 보존 실패는 기대/반환 행수·누락/중복/잘못된 색인과 병합 전 파싱 응답의 `model_output_ref`를 남긴다.
반복 AI 배치 경고는 입력 payload를 대상으로 하며 `input_fields` 같은 설정 배열은 제외한다.
`self:script`는 `args:{data:$값}`으로 값을 명시 전달한다. 기존 저장 프로그램의 input_as는 호환 경계에서 보존한다.
원본/표시 사본을 섞거나 `$변수`의 뜻을 바꾸지 않는다. 상세는 `guides/ai_words.md`·`guides/script.md`.
구조 검사는 코드로, 의미 검수는 독립 판단으로 남기는 적용 예는 `docs/IBL_EXECUTION_EVOLUTION_IMPLEMENTATION_2026_09_23.md`.

> 옛 교훈(태그-only 시절): "engines에 이질적인 게 있다"는 관찰은 옳았고, 처음엔 *이름 이전*(화장+코퍼스 비용) 대신 태그·계약·문서로 그 다름을 *드러내는* 것으로 족하다고 봤다. 그러나 노드 on/off 요구가 생기자 태그로는 못 긋는 경계(끄기 단위)가 필요해져 결국 별도 노드로 승격했다 — 분류의 실효는 *기계가 그 구분에 작용할 때* 생긴다는 원리는 그대로다. 여기선 "작용"이 노드 토글이었다.

## 5. *조합 굳히기*와 *단어 주조*를 혼동하지 마라

| | 무엇 | 사전을 늘리나 | 트리거 |
|---|---|---|---|
| **조합 굳히기** (관용구·얼린 스크립트) | 되풀이되는 의도에 *기존 단어*의 조합으로 이름을 붙임 | ❌ 안 늘림 | 되풀이가 증명되면 OK. 등록은 명시적으로(§7.5) |
| **단어(action) 주조** | 새 명명 액션 생성 | ✅ 늘림 | §4 엄격 기준만 |

→ 빈도 트리거는 **조합 굳히기엔 적합, 단어 주조엔 부적합.** 같은 잣대로 보지 마라.

### 새 액션/op는 세 얼굴이 함께 살아야 한다

| 얼굴 | 정본 | AI에게 가르치는 것 |
|---|---|---|
| **몸** | handler 구현 + `_OP_DISPATCHERS` | 실제로 실행되는가 |
| **사전** | `description` + `ops.values` + `params` | 카탈로그에서 무엇이 가능하고 어떻게 부르는가 |
| **관측** | `ibl_param_shapes.json` + fixture 반환 shape | 어떤 인자와 반환 열을 실제로 쓰는가 |

`target_description`과 `tool_json.input_schema`에 인자를 자세히 적어도 그것만으로 에이전트의 IBL 카탈로그에 인자명이 실리는 것은 아니다. 전체판은 `ibl_access.render_action_line()`이 `description`·`ops.values`를 방출하고, `⟨인자: …⟩`는 실행 기록에서 **관측된 키**만 `ibl_param_sweep.py`가 만든다. 같은 규율로 `⟨동반: …⟩`(그 낱말 뒤에 실제로 이어진 낱말)은 `ibl_partner_sweep.py`가 만든다 — 선언이 아니라 흔적이라 새 액션은 첫 조합이 관측될 때까지 비어 있다. 따라서 새 op의 설명만 추가하면 AI는 존재는 보되 호출 모양을 몰라 범용 크롤·셸로 우회할 수 있다. 호출이 쓰는 인자는 `params`에 선언하고(`data/guides/new_action_checklist.md`), 계약 조회(`describe`)가 설명·인자·반환을 내는지 확인한다.

### 역할별 교재

같은 액션 선언에서 역할별로 다른 정보를 꺼낸다. 노드·액션·op와 실행 권한은 그대로 둔다.

- 의식은 `ibl_access.planning_catalog`에서 사용 가능한 이름과 관용구를 읽는다. 이름만으로 대상이나 용도를 혼동하기 쉬운 액션에 `planning_hint`를 적으면, 계획·재규정 때 그 설명과 `ops.values`의 op 이름을 함께 보여준다. 별표는 선언된 기본값이다. 감독의 검토에는 이 설명과 관용구를 또 싣지 않는다. 감독 도구 없는 의식도 같은 계획용 사전을 쓰고 회원은 허용된 범위에서만 읽는다.
- 실행자는 `render_action_brief`에서 기존 설명과 결과 모양, 설명에 빠진 op 이름을 읽는다. `execution_hint`는 필요한 인자·범위와 이어 쓸 반환 필드를 한 줄로 알려준다. 분기가 있으면 해당 op를 키로 삼는다. 교재만으로 분명하면 바로 작성하고 불명확한 계약만 `describe`로 확인한다. 권한·승인·실행 결과 검증은 유지한다.
- 이 설명은 사용법을 고르는 보조 정보다. 이름과 호출 가능 여부는 원래 선언과 실행 환경이 정한다. [역할별 교재 비교 실험](../../docs/experiments/ibl_roles_2026_12_18/README.md)에서 의식에 전체 op를 제시하는 이득은 작아 혼동 영역에만 표시했다.

## 6. 가능성을 여는 세 가지 모드 — *큐레이션이 어디 있는가*로 고른다

| 모드 | 무엇 | 언제 |
|---|---|---|
| **A. 어휘화** (IBL 액션) | 명명된 프리미티브 | 좋은 외부 어휘가 *없는* 접근 프리미티브, 또는 취약한 *고정* 조합 압축 |
| **B. 코드** (python-exec/nodejs) | 즉석 로직 | 이미 접근 가능한 차원 안의 *일회성* 신규 로직. 유연하나 누적 안 됨 |
| **C. 접근 + 가이드** (얇은 IBL+가이드) | 액션 1개 + 가이드 파일 | **좋은 외부 어휘가 이미 존재**할 때(Cloudflare API 등) |

**외부 어휘가 있으면 Mode C를 선호하라.** Cloudflare API는 *이미 잘 설계된 어휘*다 — 재어휘화는 중복.
액션 하나(접근) + 가이드(지식) + 모델(추론)로 그 플랫폼의 전부에 닿는다. **어휘는 *소비*하는 것이지 *재생산*하는 게 아니다.**
- Mode C는 가장 확장적: 가능성이 *가이드 쓰는 속도*(싸다)로 자란다, *액션 큐레이션 속도*(비싸다)가 아니라.
- Mode C는 사전을 작게 유지한다(§1의 성질 보존). 외부 API가 진화해도 가이드만 갱신하면 됨(액션은 안 썩음).

### Mode C의 비용(정직하게)
1. **모델이 문서 보고 조합할 만큼 좋아야 함.** 지저분한 API는 얇은 래퍼가 값을 함. (모델이 좋아질수록 C가 A를 잠식 — 좋은 방향.)
2. **세밀한 *통제* 상실.** "X에 뭐든 한다"는 단일 액션은 에이전트별 제약(`allowed_nodes`)이 어렵다. 읽기/배포를 갈라야 하면 좁은 액션이 필요. **어휘화가 때로 사는 건 표현력이 아니라 권한 제어다.**
3. 그래도 *유창함*은 관용구·가이드로 누적 가능(§5).

## 7. 프롬프트 비용 — 어휘는 *상시 세금*, 가이드는 *주문형*

액션 설명은 *모든 프롬프트*의 시스템 프롬프트에 실린다(`ibl_access.render_action_line`).
Cloudflare 50개를 어휘화하면 50개 설명이 *영원히 매 프롬프트*에 붙는다 — 안 쓰는 대화에도.
가이드는 의식 에이전트가 *필요할 때만* 부른다.
→ **Mode C는 큐레이션 비용뿐 아니라 프롬프트 비용에서도 이긴다.** desc 비용은 [memory.md]·desc 길이 규율 참조.

### 7.5 관용구도 어휘다 — 상시 소개는 곧 세금 (2026-09-07 사용자 판정)

`[fn:이름]` 관용구 가운데 **시스템 프롬프트에 소개되는 것**(소개 선정 `data/workflows/introduced.json`)은 실질적으로 어휘다: 매 턴 세금을 물고, 모델이 이름으로 부른다. 그러므로 §7·§8이 액션에 요구하는 규율을 그대로 받는다 — **숫자를 마구 늘릴 수 없다.**

- **함수는 명시적으로만 생긴다**: `[self:workflow]{op:"save"}`(`[def:]`) 또는 `scripts/register_idiom.py --add`. 실행 기록에서 자동으로 뽑아 등록하거나 이름을 짓는 경로는 없다.
- **등록은 사람이**: 부정기로 에피소드 기억을 살펴 고른다 — `scripts/register_idiom.py`(관문: 구문·타입·서명·부를 수 있는가·개인 명사·이름 12자).
- **두 층**: 소개 선정에 오른 이름 = 소개(어휘) / 그 밖 = **등록만** — 이름으로 부를 수는 있으나 소개되지 않아 보통은 쓰이지 않는다. 앱 버튼처럼 명시 호출이 있는 자리가 그 층이다. 선정은 `register_idiom.py --promote/--demote`로 바꾸며 이름에 붙는다 — 본문을 개정해도 선정은 남고, 선정을 바꿔도 정의 판본·실적은 바뀌지 않는다.
- **함수 입력 연결**: `[def:이름]($첫인자,$다른인자){...}`의 첫 인자가 파이프 자리다. 명시 인자를 선언하고 전달하며, 본문 자유 변수에서 입력을 추측하지 않는다. 저장된 함수도 같은 컴파일러가 검사하고 실행한다(호환 어댑터는 2026-10-25에 없앴다).

- **호출 교재**: 상시 항목은 `[fn:이름]{슬롯: 값} → 반환 형태` + `언제:` + 파이프 입력 자리 + 본문 지문이 맞는 `입력:` 교재를 싣는다. 입력 종류·필수 조건·실패·부분 결과·다음 값 연결에 필요한 설명은 유지한다. 긴 반환 관측 필드 목록·사용 횟수·내부 골격·조합 예제는 상시 소개에서 제외한다(2026-11-01). `⟨관측⟩`는 실행 흔적이며 보장 계약이 아니다. 전체 관측 필드는 describe에, 예제는 기존 교재에 보존한다. 파이프 인자 중복 금지와 List/Record 연결 규칙은 공통 안내로 한 번만 싣는다. 계약이 부족하면 describe, 정의를 고칠 때는 `[self:workflow]{op:"detail"}`을 사용한다.
- **선정·등록 입력**: 정의의 정본은 함수 원장(`data/workflows/catalog.json` + `revisions/`)이고 소개 선정은 같은 폴더의 `introduced.json`이다. 등록·개정은 `scripts/register_idiom.py`(`--add`·`--update --reason`·`--refresh`), 묶음 등록은 `scripts/register_webapp_idioms.py --seed-file`로 한다. 개정은 새 판본으로 서고 옛 판본은 원장에 남으며, 실적은 판본마다 따로 쌓인다. 호출 교재(`data/idioms/current_call_lessons.json`, 옛 `curated.json`)는 저장 본문과 일치할 때만 표시한다.
- **선정 기준**: 중간 판단 없이 끝나는 반복 구간, 적은 인자, 앞뒤 통화 연결, 명확한 결과·실패 계약. 등록기의 40자 절감 하한은 짧은 표현을 막았으므로 호출이 더 길어지는 경우만 거절한다. 임의 본문 생성 중단·개인 명사·사건 고정값 관문은 유지한다. 입력 함수 추출은 원문의 AST 보존을 별도로 검증한다.
- **내부 AI 호출 0**(2026-09-09 재확인): 상시 관용구 안에 원샷·AI 요약·평가 호출을 숨기지 않는다. 하위 fn·workflow·script·each·criteria까지 확인하며, 확인할 수 없는 동적 코드를 AI 없음으로 인증하지 않는다. 수동 등록 뒤 `/packages/reload`는 관용구 지도와 잎 액션 병기도 즉시 비운다. 추가 선정 3개의 입력·결과·검증은 [비-AI 관용구 확장](../../docs/IBL_IDIOM_EXPANSION_2026_09_09.md)에 기록한다.
- **목록 조회 표현 교체(2026-09-12 사용자 선정)**: `열추려보기{목록,열,개수}`(select→take), `정렬해추리기{목록,기준,내림차순,열,개수}`(sort→take→select)를 상시 소개한다. 최근 조사·쇼핑·여행에서 반복된 조합이며 AI·저장은 없다. 운영 사용 기록이 없던 `원장에누적`·`위치마다읽기`는 명시 호출용으로 내려 소개 수 6개를 유지한다. 원래 변수와 실패·잘림 표지를 보존하고, 개수는 take의 양수/음수/0 규약을 따른다. 정의·호출 용례·강등 사유는 `data/idioms/curated.json`, 결과 계약 검증은 `backend/test_idiom_list_views_2026_09_12.py`에 있다. 모델 선택률·시간 절감은 별도 실측 대상이다.
- **노출 지렛대 넷(2026-09-09, 사용자 지시 "1에서 4까지 전부")** — 09-09 노출 실험(54회)에서 자족형 관용구 둘은 적용 과제 6/6 에서 이름으로 불렸고 앞 통화를 파이프로 받는 위치마다읽기는 1/6 이었다. 그 갈림에서 집행한 규약: ①**자족형 서명** — 앞 통화에 기대는 관용구는 그 통화를 명시 슬롯으로 받는다(`위치마다읽기{위치, 개수, 줄수}`; 서명 개정은 `register_idiom.py --update --resign` 으로만) ②**'언제'는 생산자가 아니라 입력 모양** — "grep 결과"가 아니라 "파일·줄번호 열이 있는 목록(grep·JSON·filter 결과)" ③**생산자가 다른 조합 용례** — 호출 교재의 조합 용례로 싣는다(같은 관문 통과) ④**어휘 목록 병기** — 관용구는 어휘이므로 부록(`<ibl_idioms>`)만이 아니라 대체하는 **잎 액션 줄 바로 아래** `↳ 관용구 [fn:이름] (호출·용도: ibl_idioms)`로 상세 소개 위치만 가리킨다(2026-11-01 중복 설명 축약)(어느 낱말 옆인지는 몸의 마지막 잎 액션에서 파생, 코드에 이름 없음). `build_environment(expose_idioms=False)` 가 병기·부록을 함께 끈다(노출 실험의 비노출 조건). 결과·한계 = `docs/IBL_IDIOM_EXPOSURE_LEVERS_2026_09_09.md`.

- **노출 조정(2026-09-21 사용자 선정)**: 최근 72시간에 호출이 없던 `고치고확인하기`·`미처리만고르기`는 등록과 명시 호출을 유지하고 상시 지도·잎 액션 병기에서 제외한다. `직전보고서찾아읽기`는 전역 노출로 올리지 않고 [AI 동향 보고서 가이드](../guides/ai_trend_report.md)에서 소개한다. 파일명 순서·앞 160줄 계약과 추가 열람·첫 작성 처리를 함께 안내한다.
- **노출 조정(2026-11-12 사용자 선정)**: 10-29~11-12 사용 에피소드 362건에서 호출이 0회였던 `좁혀서읽기`·`열추려보기`·`정렬해추리기`는 등록과 명시 호출을 유지하고 상시 지도에서 제외한다. `주소마다읽기`는 같은 기간 손 조합 244회 대 호출 10회여서 서명을 개정했다 — 주소 문자열 목록, 4병렬, 선택 인자 `길이`(페이지당 앞부분 한 행), 수집 단계 실패의 주소별 보고(`ok`·`sources`). 입력 목록 자체의 실패·잘림은 종전대로 거절한다. `검색묶음추리기`는 상시 소개로 올리고 `기간`을 선택 인자(기본 0=제한 없음, 질의별 `days`)로 고쳤다 — 게시일을 주지 않는 출처는 기간을 거절한다. 호출 교재는 `data/idioms/current_call_lessons.json`, 경계 시험은 `backend/test_exposed_idiom_boundaries.py`·`scripts/test_ai_trend_idioms.py`, 집계 근거는 2026-11-12 감사(궤적 `ibl.started`·`supervision.tool.started`)다.

`미처리만고르기`는 다시 상시 소개한다. 같은 키의 첫 후보를 남기고 이미 처리한 키를 제외하며 후보의 순서를 보존한다. 자료의 개정판도 새 후보로 다루려면 식별자와 판본을 복합 키로 쓴다. `검색묶음추리기`에 선택 인자 `순서기준`을 주면 수집한 후보를 모두 유지하면서 읽을 순서를 정할 수 있다. [검색 가이드](../guides/web_search.md)

현재 작성 설명은 `describe`의 실행 계약과 사전의 `authoring_hint`를 함께 사용한다.
마법책·수동 모드의 화면 설명도 같은 생성 함수를 쓰며, 고른 액션은 활성·허용 범위와 판본 2 계약을 주입한다.
`target_description_edition:1`인 구판 설명은 새 작성 안내로 주입하지 않는다.
주 조합 교재뿐 아니라 업무 가이드의 `example` 표시 코드도 실제 컴파일러로 검사하고,
문자열·예약 입력·파일 본문·표의 값 전달은 `test_ibl_composition_teaching.py`에서 실행 검증한다.

## 8. 어휘는 *축적*이 아니라 *가꾸는(garden)* 것이다

- **무절제한 단어 주조 = 언어 안의 도구 폭증.** 어휘는 작업보다 *느리게(sublinear)* 자라야 자산으로 남는다.
- 규율은 *안 만드는 절제*만이 아니라 **조합/op-통합이 단어를 불필요하게 만들면 합치고 쳐내는 리팩토링.**
- **증거: 332 → 199 → 144 → 111(→ 이후 141 → 157 → 162 → 163 → 159[2026-08-05 개념중복 압축 1단계: fs_query·self:agents·run_pipeline·image_critic·output op:file 흡수] → 155[같은 날 2단계: 검색 5액션(ddg/naver/gnews/hn/guardian)→search{source} — web-kr 패키지 은퇴·guardian 은 study→web 이주] → 152[2b+슬라이드 일원화: search_books→book{source:"google"}·engines:slide·slide_shadcn→self:slide{op:create}] → **150**[영상 일원화: engines:html_video·remotion 은퇴→self:deck{op:"video"}]).** op 어휘화 + 사용성 재감사 + 안드로이드 45액션→1액션 통합으로 *더 적은 단어 + 파라미터 분기*가 *더 많은 행동*을 표현했다. 언어가 작아지며 더 강해졌다. 111에서 163으로의 재증가는 폭증이 아니라 §3의 *접근 차원* 추가(비즈니스 도메인·메신저/커뮤니티·통화 변환자·국회도서관 인물/학위논문·공개 표면 가족[포털/공개파일/가족신문/게시판]·숙박/개체해소/중고·몸 부탁·USB 손발·내 음악 등 — 갖지 못한 키·하드웨어·몸·청중을 여는 어휘)다 — 규율은 단어 수의 단조 감소가 아니라 *작업보다 느린(sublinear)* 성장이다. ([architecture_ibl_op_vocabulary], [architecture_ibl_single_action_pattern])

## 9. 왜 이게 indiebizOS에게만 가능한가 (해자)

강력한 *최소* 어휘는 *하나의 작업 분포*에 최적화돼야 한다. 플랫폼 벤더는 못 한다:
- **일반성**이 큐레이션(narrowing)을 금지 — 누구의 150개?
- **개방 세계**(MCP)가 닫힌 문법과 양립 불가 — 안 고르려고 만든 것.
- **멀티테넌트**라 어휘와 짝지을 *단일 누적 기억*이 없음.
- **락인 유인**이 깨끗한 *이식 가능* 언어와 반대.

개인은 *하나의 분포*이기에 자기 어휘를 큐레이션할 수 있다. **IBL은 그들이 만들기를 거절한 게 아니라, 그들의 형태가 못 만들게 막는 것.** ([architecture_avoid_vendor_layer], [architecture_ibl_as_vocabulary])

---

## 개선 시 의사결정 체크리스트

새 기능/도구를 IBL에 넣을지 고민될 때, 순서대로:

1. **좋은 외부 어휘(API/SDK/CLI)가 이미 있나?** → 있으면 **Mode C**(접근 액션 1개 + 가이드). 재어휘화 금지.
2. **기존 IBL 단어 + 조합으로 *짧게* 표현되나?** → 되면 **그냥 조합**(단어 만들지 마라). 자주 쓰면 *관용구*로 굳힌다(§7.5).
3. **고유 접근(키·하드웨어·계정)을 여나?** → 열면 **Mode A**(어휘화). 차원을 추가하니까.
4. **길고 깨지기 쉬운 고정 조합인가?** → 맞고 *안 변하면* Mode A(신뢰성 압축). *변하면* Mode B/조합(유연성 유지).
5. **일회성 신규 로직인가?** → **Mode B**(코드).
6. 어느 경우든 **유창함은 관용구·가이드로 누적**하되 **사전은 최소로.** 조합이 흡수한 단어는 *쳐내라.*

**한 줄 요약: 외부 어휘는 빌리고(C), 기존 단어로 되면 조합하고(B/조합), 고유 접근·취약 고정 조합에만 단어를 만들어라(A) — 그리고 사전은 늘 가꿔라.**

## 조작 대상과 지각의 경계

`limbs`의 어휘는 사용하는 도구·기기를 가리킨다. 그 대상의 탐색·관찰·조작은 같은 어휘의
`op`로 모으며, 읽기/쓰기와 반환값은 각 op가 선언한다. `sense`는 알아내려는 정보·지각 능력을
중심으로 구성한다. 조회라는 이유만으로 대상의 동작을 sense에 따로 두지 않는다.

YouTube는 `limbs:youtube`의 search/info/transcript/languages/channel/summarize/play/add/skip/seek/queue/stop/download/relay로 제공한다. 기본은 search이며 조회·재생의 효과와 반환은 op별로 선언한다. `ops.runs_on`을 쓰는 액션은 기본 `runs_on:anywhere`로 각 몸의 사전에 남기고, op별로 실행 위치를 제한한다. 폰의 검색·재생·큐는 로컬, PC 전용 조회·요약·다운로드·릴레이는 허브로 위임한다.

CCTV·공개 웹캠은 `limbs:cctv`의 search/nearby/open/capture/stats/refresh로 제공한다.
nearby의 `source:"windy"`는 공급처 선택이다. op를 생략하면 open을 실행한다.
`ops.lands_on`은 실행 목적지(hub/body) 또는 회원 비공개(false)를 선언하며 빌드·실행이 함께 검증한다.

## 액션 카테고리

전 액션(수·노드별 내역은 아래 '핵심 노드 분류' — 빌드 파생)은 프롬프트 가독성을 위해 카테고리로 그룹화된다. 카테고리는 순수 표시 목적이며, 런타임 동작에 영향을 주지 않는다. 에이전트는 항상 구체적 액션명을 직접 사용해야 한다.

| 카테고리 | 의미 | 올바른 사용 예시 |
|---------|------|----------------|
| `search` | 찾기 | `[sense:search]{query: "AI 뉴스"}` |
| `get` | 가져오기 | `[sense:stock]{op: "quote", ticker: "AAPL"}` |
| `list` | 나열하기 | `[self:blog]{op: "posts"}` |
| `create` | 만들기 | `[self:slide]{op: "create", instruction: "발표 핵심을 한 장으로"}` |
| `control` | 조작하기 | `[limbs:screen]{op: "click", x: 100, y: 200}` |
| `fs` | 파일 조작 | `[self:read]{path: "report.pdf"}` |
| `io` | 결과 출력 | `[self:write]{path: "result.md", content: "..."}` |
| `send` | 보내기 | `[others:channel_send]{channel_type: "gmail", to: "user@mail.com", subject: "제목", body: "내용"}` |

프롬프트에서 `<action-categories>` 태그로 표시되며, 각 카테고리에 속한 구체적 액션명이 나열된다. RAG 시스템이 정확한 액션명을 안내하므로, 에이전트는 카테고리명이 아닌 액션명을 직접 써야 한다.

## 액션 group

각 액션은 `group` 필드를 가진다. group은 같은 노드 안에서 액션의 소속/맥락을 나타낸다. 예: limbs 노드의 `youtube`는 영상 조회·재생을 같은 대상으로 묶고, `browser`는 브라우저 제어를 묶는다. 읽기/쓰기 여부는 group이 아니라 op의 계약을 따른다.

| 노드 | 주요 group | 설명 |
|------|-----------|------|
| limbs | browser, screen, device(phone), media, cctv, cloudflare, launcher | 각 제어 대상별 구분 |
| sense | investment, culture, research, location, web, real_estate, shopping, world, device(phone) | 정보 소스별 구분 |
| self | photo, blog, memory, health, file, storage, schedule, workflow, event, collect, output, system | 관리 영역별 구분 |
| engines | media_produce, web_builder | 생산물 유형별 구분 |
| others | delegation, channel, business | 소통 유형별 구분 |

## 액션 runs_on (어디서 도는가 — 폰 네이티브)

각 액션은 선택 필드 `runs_on`으로 실행 환경을 선언한다 (미지정=`anywhere`).
- `anywhere`(기본): 이식 가능 로직/HTTP. 단 handler/driver 라우터는 **검증된 폰 패키지**일 때만 폰서 실행.
- `pc_only`: 데스크톱(맥·리눅스·윈도우) 하드웨어·무거운 의존·미검증 패키지(예: `limbs:os_open`/`open_window`=데스크탑 GUI, `self:manage_events`=무거운 api_system_ai 의존). 폰서 직접 실행 못 함 → **허브(데스크톱)에 단건 라우팅**(아래 분산 IBL).
- `phone_only`: 폰 하드웨어 전용 실행 환경. 신문·보고서 공유와 런처의 클립보드 수신은 폰 앱 등록 스크립트로 실행한다.
- **지표어(indexical) 감각** (2026-07-22): `sense:here`(현재위치)·`sense:see`(카메라)·`sense:listen`(마이크)는 phone_only 를 벗었다 — 뜻은 몸 독립이고("지금 나 어디?") *어떻게 답하나*만 몸마다 다르다(폰=GPS/카메라, 데스크톱=`desktop_av` 프로브). 하드웨어가 없으면 거짓말 대신 `no_hardware` 로 정직하게 통화를 돌려준다.
- **파일 듣기** (2026-09-10): `[sense:listen]{path}`는 파일 전사, `{path, question}`은 소리 내용 분석, `{path, op:"inspect"}`는 원본 신호 검사다. path 생략 시 기존 마이크 동작. 파일에 마이크는 불필요하며 실행·감독은 같은 구간 분석 증거를 재사용한다. [오디오 듣기 가이드](../guides/audio_listen.md).
<!-- RUNS_ON:START -->
- 현 분포: `anywhere` 122 · `pc_only` 27 · `phone_only` 0. (빌드 파생 — 손 수정 금지)
<!-- RUNS_ON:END -->

**분산 IBL — 액션이 실행 단위(폰↔맥 연합)**: 폰 프로파일에서 엔진(`ibl_engine.execute_ibl`)은 폰서 못 도는 액션을 거부하지 않고 **맥에 단건 위임**(`_forward_to_mac` ↔ 맥→폰 `forward_to_phone` 대칭). 이 chokepoint를 합성 code(`&`/`>>`/`??`)의 각 leaf가 거치므로 **혼합 code도 액션별로 쪼개져** 일부는 폰·일부는 맥서 실행되고 결과가 한 봉투로 결합된다(예: `[sense:weather] & [sense:world_bank]` → weather=폰·world_bank=맥). 맥 도달=`INDIEBIZ_MAC_URL`+`INDIEBIZ_MAC_PASSWORD`(원격 런처 세션), 미설정이면 graceful 에러. **맥→폰 도달(2026-06-17 라이브)**=`INDIEBIZ_PHONE_URL`+`INDIEBIZ_PHONE_TOKEN`: 폰 `phone_api` 미들웨어가 비localhost 요청에 `X-Phone-Token`을 검증(hmac.compare_digest, localhost=WebView 자기접속은 통과), 맥 `forward_to_phone`가 그 토큰을 자동 동봉. 폰 백엔드는 **앱 UI 없이 상주**(`AgentForegroundService`가 `App.ensureBackend()` 기동·START_STICKY·부팅 재기동)하고 **토큰이 있을 때만 `0.0.0.0`(LAN) 바인드**(노출과 인증을 한 묶음 — 토큰 없으면 `127.0.0.1` 전용). 빌린 산출 파일은 `_pull_remote_artifacts`로 양방향 회수(맥←phone_only·폰←mac_only). 보안: 양방향 게이트(맥→폰=토큰/폰→맥=HTTPS 터널+런처 비번), 인터넷 비노출(폰=LAN 한정), caveat=맥→폰 LAN 평문 HTTP(가정 WPA2 저위험·공용 WiFi 금지). 폰=몸(센서·신원·렌더) 자급·머리(연산)는 맥 연합 — 클라이언트-서버 아니라 주권 피어들의 협력(미래 피어=같은 뼈대+허가 층).

계기 가시성은 실행 위치와 **직교**: app 블록은 폰서 기본 노출(실행은 라우팅이 로컬/맥 결정), `app.phone_render: false`만 숨긴다(폰서 못 보여주는 출력=맥 브라우저·네이티브창, 또는 미검증 보류=ytmusic 오디오).

빌드가 `runs_on` + 검증 패키지(`build_ibl_nodes.PHONE_VERIFIED_PACKAGES`)에서 `data/phone_manifest.json`을 파생한다 —
폰 임베드 빌드의 번들 패키지·앱 계기 필터·엔진 라우팅의 단일 진실 소스. PC에선 무영향(전 액션 실행).

---

**공개 사전의 소스**는 코어 YAML과 패키지 `ibl_actions.yaml`이다. API 레지스트리는 공급자 연결 자료이며, 공개 사전에 API 낱말을 자동 재등록하지 않는다. 기능 통합 뒤에도 과거 API 이름이 다시 노출되지 않도록 한다.

## 노드 (6-Node 구조 — Phase 25 5-Node 재구조화 + 2026-06-30 table 분리)

### 핵심 노드 분류

<!-- IBL_STATS:START -->
총 **149 액션** — sense 37 · self 55 · limbs 11 · others 16 · engines 5 · table 25
<!-- IBL_STATS:END -->
(위 줄은 빌드가 레지스트리에서 재생성 — 손 수정 금지)

(2026-08-16 **`table:rename`·`table:flatten` 신설** — 관계대수 ρ(rename)와 unnest(flatten). rename 은 *소스가 다른 통화를 join 하기 전에 키를 맞추는* 자리를 메우고, flatten 은 `[table:each]` 가 낸 중첩 결과를 한 판으로 모은다. 둘이 붙어 통화 대수가 닫힌 계급으로 완결 → 142에서 **144**. 이전: 2026-08-15 **연락처를 이웃의 op 로 흡수**: `others:contact` 은퇴 → `[others:neighbor]{op: "contact_add"|"contact_update"|"contact_delete"}`. 근거는 구조다 — contact 에는 **list op 이 없었고**(연락처는 neighbor detail 안에 실려 나온다) 전 op 가 부모 id(neighbor_id) 또는 자식 id(contact_id)를 요구했다 = 대등한 원장이 아니라 **자식 컬렉션**. `self:ledger` 의 item 이 add_image/remove_image 를 자기 op 로 갖는 것과 같은 모양. ★`self:ledger{store:"contact"}` 로 접지 않은 이유: store 축은 *대등한 원장*의 축인데 연락처는 대등하지 않다 — 넣었으면 store 가 거짓말을 시작했을 것이다. ★`others:neighbor` 자체는 유지 — `others`(타자) 노드 축이 실질 정보를 나르므로 `self:ledger` 로 옮기면 "이웃은 나다"가 된다. 코퍼스 0행(이관 없음)·메신저 계기 템플릿 2건 재배선 → 143에서 142. 이전: **지역정보 3형제 은퇴**: `sense:search_local`·`sense:local_query`·`self:local_save` + local-info 패키지 삭제. ★`search_local` 은 중복이자 **이미 죽어 있었다** — `[sense:search]{source:"naver", type:"cafe"}` 가 같은 일을 하고(라이브 대조: 후계 3건 vs 은퇴어 0건, 스크래핑 정지) 계수 19는 "호출됐다"이지 "결과를 냈다"가 아니었다. `local_save` 는 유일한 쓰기 경로인데 계수 0이고 수집 트리거가 없어 원장이 9개월 정지(최신 글 2025-11) → `local_query` 는 얼어붙은 39행을 읽고 있었다. ★부수 수리: 합성 용례 생성기 3종이 `local`(지역)을 **로컬 파일**로 오해해 `[self:local_save]{path:...}` 를 파이프 싱크로 쓰고 있었다(그 액션은 path 를 안 읽는다) → 정본인 `[self:write]` 로 교정(10건). 코퍼스 16행 중 5행은 search naver/cafe 로 이관, 11행은 후계어 없어 삭제. ★`area` 기본값이 `"오송"` 으로 하드코딩돼 있었다 — 세계의 명사가 코드에 박힌 "명사의 자리" 위반의 순수한 형태(패키지와 함께 소멸) → 146에서 143. 이전: **사업 원장 통합**: `self:business`·`business_item`·`business_document`·`work_guideline` → **`[self:ledger]{store, op}`**. 헌법 "명사의 자리" 집행 — 비즈니스·아이템·문서·지침은 *세계의 명사*라 어휘 이름이 아니라 데이터(store 라벨)가 나른다. 조항은 2026-08-06 선포인데 이 어휘들은 06-12 부터 있어 소급된 적이 없었다. ★store 는 Object Type 선언이 아닌 자유 라벨이라 "선행 명사 스키마 금지"와 충돌하지 않는다. ★저장 구조 무변경(사용자 판정): 기존 테이블로 라우팅만, 데이터 이관 0. ★부수 이득: `save`(business·item)와 `update`(document·guideline)가 같은 연산인데 이름만 달랐다 → `save` 통일. store 에 없는 op 는 가능한 op 를 알려주며 명시 거절. 코퍼스 41행 이관 → 149에서 146. 이전: **라디오 재생 제어 흡수**: `[limbs:player_status]`·`[limbs:volume]` 은퇴 → 당시 라디오의 상태·음량 op. 둘 다 desc 는 "음악·라디오"라고 선언하면서 구현은 라디오 모듈 전역만 만졌다(`limbs:explorer` 의 "Finder" 거짓말과 같은 부류 — 그건 이미 은퇴 사유였다). volume 의 "mpv IPC" 도 거짓(구현 docstring 이 "mpv 재시작 방식"). ★`limbs:radio_favorite` 는 **접지 않았다** — 즐겨찾기는 원장 CRUD 라 재생 제어와 `op` 축의 의미가 다르다(섞으면 한 축이 두 개념을 나른다). 코퍼스 11행 이관 시 곡/노래 의도 3행은 라디오가 아니라 `[limbs:youtube]{op:"queue"}` 로 정직 재배선(거짓 desc 를 보고 쓰인 행들 — 08-15 1차 "파인더→os_open" 선례). ⏳잔여 갭: 로컬 음악 재생 상태는 표면 `<audio>` 가 쥐고 있어 보고할 액션이 없다 → 151에서 149. 이전: 2026-08-15 **고차 문장**: `[table:each]{do, as, limit, on_error}` 신설 — 문장을
값으로 받는 유일한 변환자. 같은 날 M1 로 문장 자리의 이름을 `do` 하나로 통일[trigger.pipeline·
workflow.steps·schedule.pipeline·manage_events.event_action·delegate.steps 를 `do` 별칭으로 흡수 —
핸들러 읽기키는 불변]. 정본 docs/HIGHER_ORDER_SENTENCE_DESIGN.md → 150에서 151. 이전: 2026-08-05 영상 어휘 정리: engines:html_video·engines:remotion 은퇴[영상의 정본 경로=`[self:deck]{op:"video"}` 덱→나레이션 MP4 결정화, 합성 파이프라인은 함수층 잔류·remotion-video 패키지 not_installed] → 152에서 150. 같은 날 슬라이드 어휘 일원화: engines:slide·slide_shadcn→`[self:slide]{op:"create"}`[lecture_id 미지정=스크래치 덱, aesthetic 관통] → 154에서 152. 같은 날 2b: search_books→`book{source:"google"}` 흡수[classic 은 서지↔원문 동음이의로 병합 금지 판정] → 155에서 154. 같은 날 2단계: 검색 5액션[search_ddg/naver/gnews/hn/guardian]→`search{source}` 하나 — web-kr 패키지 은퇴[naver 흡수]·guardian 은 study→web 이주 → 159에서 155. 같은 날 1단계: fs_query→file_find 메타 모드·self:agents→others:agents·run_pipeline→workflow{op:run}·image_critic→image_read{op:critic}·output op:file→write[파이프 싱크 겸용] 흡수 → 163에서 159. 이전: 웹앱 등기부[self:webapp] 추가 → 162에서 163. 이전: 몸 부탁[others:ask]·USB 손발[self:limb·limbs:guestpc]·신문 발행 결정화[engines:newspaper]·내 음악[self:music] 추가 → 157에서 162. 이전: 공개 표면 가족[others: portal/showcase/family_news/bulletin/publish/follow]·숙박/개체해소/중고[sense: stay/entity/used]·공급망 게이트[self:install_lib]·아이콘[engines:icon] → 157. 이전: engines 변환자/emitter 13종을 신규 `table` 노드로 분리(2026-06-30, 노드 5→6). 이전: `self:package` 생애주기 어휘 → 143).

현재 수치의 정본은 위 빌드 구간이다. 아래 표는 각 노드의 역할과 대표 예시이며 전수 목록이 아니다.

| 노드 | 역할 | 대표 액션 |
| --- | --- | --- |
| `self` | 파일·문서·시트·기억·원장·작업·저장 프로그램 관리 | read, write, document, sheet, memory, forage, ledger, script, task, workflow |
| `limbs` | 기기·브라우저와 미디어 대상의 조회·조작 | browser, screen, phone, guestpc, youtube, cctv |
| `sense` | 외부 정보와 몸별 감각의 획득 | search, crawl, stock, realty, paper, researcher, phone, here, listen, see |
| `others` | 위임·소통·이웃·공개 표면 | delegate, ask, messages, feed, neighbor, publish |
| `engines` | 이미지·웹 생성 및 문서 렌더링 | image, image_read, web, render |
| `table` | 값의 변환·집계·반복·출력 | filter, sort, select, groupby, join, each, chart, spreadsheet, document |

**Phase 25 통합 맥락:**
- source → sense(78): 외부 정보 인식의 "감각 기관" 역할
- system → self(75): 개인 영역 관리의 "자기 중심"
- interface + stream → limbs(96): 장치/미디어 조작의 "손발"
- team + messenger → others(13): 타인/협업의 "다른 개체"
- forge(46) → engines: 복잡한 프로세스를 기동시켜 결과물을 생성하는 "엔진"

**self 주요 액션:**

| 주요 액션 | 설명 | 예시 |
|----------|------|------|
| `notify_user` | 사용자에게 알림 전송 | `[self:notify_user]{message: "작업이 완료되었습니다"}` |
| `output` | 결과를 목적지로 내보냄 (op: gui/clipboard). 파일 저장은 `write`(파이프 싱크 겸용) | `[self:output]{op: "gui", content: "..."}` |
| `goal` (op: list) | 등록된 목표 목록 조회 | `[self:goal]{op: "list", status: "active"}` |
| `goal` (op: status) | 목표 상태/진행도 조회 | `[self:goal]{op: "status", goal_id: "goal_001"}` |
| `goal` (op: kill) | 목표 취소/중단 | `[self:goal]{op: "kill", goal_id: "goal_001"}` |
| `goal` (op: log) | 시도 기록 (전략 에스컬레이션) | `[self:goal]{op: "log", task_id: "T1", approach_category: "api", description: "REST 호출", result: "failure"}` |
| `goal` (op: attempts) | 시도 이력 조회 | `[self:goal]{op: "attempts", task_id: "T1"}` |

**others 주요 액션:**

| 주요 액션 | 설명 | 예시 |
|----------|------|------|
| `delegate` | 동료 에이전트에게 작업 위임 | `[others:delegate]{agent_id: "심장전문", message: "..."}` |
| `delegate` (비동기) | 에이전트에게 작업 위임 (비동기) | `[others:delegate]{agent_id: "투자컨설팅", message: "..."}` |
| `delegate_project` | 다른 프로젝트 에이전트에게 위임 | `[others:delegate]{scope: "cross", project_path: "투자/투자컨설팅", message: "..."}` |
| `channel_send` | 메시지 발송 (gmail/nostr) | `[others:channel_send]{channel_type: "gmail", to: "user@mail.com", subject: "제목", body: "내용"}` |
| `messages` | 메신저 — 대화 목록/스레드 (op 분기) | `[others:messages]{op: "inbox"}` · `[others:messages]{op: "thread", neighbor_id: 3}` |
| `feed` | 커뮤니티 피드 (IndieNet) 조회/게시 | `[others:feed]{op: "read"}` · `[others:feed]{op: "post", content: "..."}` |
| `board` | 커뮤니티 보드 관리 | `[others:board]{op: "list"}` |
| `nostr` | IndieNet/Nostr 계정 (신원·릴레이) | `[others:nostr]{op: "profile"}` · `[others:nostr]{op: "rename", name: "..."}` |
| `neighbor` | 이웃 CRM — 조회/관리 + **연락처**(op: list/detail/save/delete/favorite/merge/contact_add/contact_update/contact_delete) | `[others:neighbor]{op: "list"}` · `[others:neighbor]{op: "detail", name: "김사장"}` · `[others:neighbor]{op: "contact_add", neighbor_id: 3, contact_type: "gmail", contact_value: "a@b.c"}` |
| `auto_response` | 자동응답 토글 (PC 전용) | `[others:auto_response]{op: "status"}` · `[others:auto_response]{op: "start"}` |

### 수족 노드 — limbs (장치 제어 + 미디어 재생)

구성: browser·screen·phone·guestpc 등 기기 제어와 youtube·cctv 등 대상별 조회·조작. 정확한 op·실행 위치는 레지스트리의 액션/연산 계약을 따른다.

| 주요 액션 | 설명 | 예시 |
|----------|------|------|
| `browser_navigate` | 웹 페이지 탐색 | `[limbs:browser]{op: "navigate", url: "https://example.com"}` |
| `snapshot` | 브라우저 페이지 스냅샷 | `[limbs:browser]{op: "snapshot"}` |
| `click` | 요소 클릭 | `[limbs:browser]{op: "click", element: "검색 버튼"}` |
| `screen` | 데스크톱 화면 제어 (op: snapshot/click/type) | `[limbs:screen]{op: "snapshot"}` |
| `youtube` (channel) | YouTube 동영상·채널 조회 (op 분기). `channel`은 `handle`·`url`·`channel_id` 중 하나를 받음 | `[limbs:youtube]{op: "channel", handle: "@YouTube", limit: 3}` |
| `youtube` (play) | 유튜브 재생 | `[limbs:youtube]{op: "play", url: "유튜브 링크"}` |
| `cctv` | 카메라 탐색·열기·캡처·소스 관리 | `[limbs:cctv]{op:"search", query:"광화문"}` / `[limbs:cctv]{op:"stats"}` |
| `youtube` (download) | 유튜브 미디어 다운로드 | `[limbs:youtube]{op: "download", url: "유튜브 링크"}` |

### 감각 노드 — sense (외부 정보 수집 + 내부 데이터 조회)

구성: 외부 정보 수집(웹 API, 크롤링) 중심. 사진/블로그/건강 등 로컬 DB 조회는 self 노드로 이동(`[self:photo]`/`[self:blog]`/`[self:health]`).

| 주요 액션 | 설명 | 예시 |
|----------|------|------|
| `search` | 통합 검색 — source: ddg(기본)/naver(한국어, type 도메인)/gnews(뉴스)/hn(Hacker News)/guardian(가디언) | `[sense:search]{source: "naver", query: "청주 맛집", type: "blog"}` |
| `stock` | 주가·시세 (op 분기) | `[sense:stock]{op: "quote", ticker: "삼성전자"}` |
| `crawl` | 웹 크롤링 | `[sense:crawl]{url: "https://..."}` |
| `company` | 기업 펀더멘털 (op 분기) | `[sense:company]{op: "profile", ticker: "삼성전자"}` |
| `stay` | 숙박·단기임대 (source 분기 goodchoice/33m2/tourapi) | `[sense:stay]{region: "제주", type: "hotel"}` |
| `world_bank` | 세계은행 지표 (지표명·국가명 자연어 내부해소) | `[sense:world_bank]{indicator: "인구", country: "한국"}` |
| `researcher` | 연구자 검색 (op: find/coauthor) — 국회도서관 국가학술정보(LOSI). 동명이인을 소속·생년으로 분리, 공저자 추적. 인물 찾기 | `[sense:researcher]{op: "find", name: "홍길동"}` |
| `paper` | 학술·학위논문 검색/다운로드 (op: search/download, source 분기 openalex/arxiv/pubmed/semantic + `nanet`=국회도서관 학위논문·국내학술) | `[sense:paper]{op: "search", query: "베이지안", source: "nanet"}` |
| `search_photos` | 사진 검색 | `[self:photo]{op: "search", query: "가족"}` |
| `rag_search` | 블로그 RAG 검색 | `[self:memory]{op: "search", query: "AI"}` |
| `save_health` | 건강 기록 저장 | `[self:health]{op: "save", type: "blood_pressure", ...}` |

### 엔진 노드 — engines (콘텐츠 생성)

| 노드 | 액션 수 | 설명 | 주요 액션 |
|--------|---------|------|----------|
| `engines` | 5 | 이미지 생성·읽기와 평가, 웹사이트 제작, 문서 렌더링 | image, image_read, web, web_site, render |

특징: 복잡한 프로세스를 기동시켜 결과물을 산출하는 엔진 노드.

---


## 앱 표면 노출 — `app:` 블록 (2026-06-11)

이 절은 앱 표면의 선언·입력 템플릿 계약이다. 아래 저장된 액션 템플릿의 입력 치환은
표면이 담당하며, 현재 IBL 프로그램의 문자열 보간·함수 문법과 구별한다.

액션을 **앱 모드 계기(GUI)**로 노출하려면 src 액션 정의에 선택적 `app:` 블록을 단다. 액션이 자기 입력 폼·IBL 호출 템플릿·결과 표현을 스스로 선언하고, 표면(데스크탑 `GenericInstrument.tsx` / 원격 런처 웹앱)은 이를 해석만 한다 — **app: 블록 1개 = 모든 표면에 동시 등장, 표면별 코드 0줄.**

```yaml
      crypto:
        ...                       # 일반 액션 필드
        app:
          icon: 🪙
          name: 코인              # 계기 표시명 (단독 계기는 icon+name 필수)
          order: 6                # 홈 그리드 정렬
          auto_run: true          # 열자마자 기본값으로 실행
          inputs:                 # text/select(+options_action)/chips/required/default
          - { key: coin, type: text, default: BTC, chips: [BTC, ETH] }
          edition: 2              # 템플릿 판본(2026-10-05) — 아래 '표면 바인딩' 참조. 선언 필수
          action: '[sense:crypto]{coin: $coin}'      # $key=입력(타입 보존). 빈 입력=미지정 → 그 인자 생략
          view:                   # 프리미티브 목록은 아래 어휘 줄 참조(빌드 가드가 동기 검증)
          # compose: 하단 작성바 — $text=작성, {field}=드릴 데이터. 전송 후 새로고침
          # item_click.tabs: 드릴 상세 탭(대화↔이웃정보 등) — 한 액션 데이터를 탭별 view 로 분할
          # card_list 의 thing: {kind: 웹문서, id: url, label: name} — 행이 어떤 사물인지. 그 종류를 받는 동사(thing_args 의 menu)와
          #   저장된 종류별 방법이 행의 버튼이 된다(app_item_menu.py). 버튼을 앱에 따로 적지 않는다.
          # item_click.recursive: 드릴 안의 드릴이 '지금 보고 있는 화면(view 또는 tabs)'을 그대로 재사용(view 와 배타).
          #   깊이를 모르는 트리(폴더 등)를 한 벌 선언으로 탐색 — 손으로 중첩하면 그 깊이에서 막힌다.
          # form/editable_list: $field=입력값, {field}=드릴 데이터 → 저장/추가/삭제 액션 실행 후 새로고침
          - { type: metric, big: '{data.current_price_krw|num}', trend: data.change_24h_percent }
```

- view 프리미티브 16종: metric / kv / kv_list / card_list / image_grid / sparkline / list_action / thread / form / editable_list / map / calendar / group / blocks / media_player / engine — media_player=오디오 플레이어(items의 src 필드=파일 절대경로/URL → HTML5 `<audio>`, 백엔드 `/launcher/file` 서빙 · 원격/폰 파리티), card_list=+item_click 드릴·탭·compose, image_grid=+button 행 버튼(label/action/confirm/refresh — list_action button 과 같은 어휘, 사진 빼기 등), thread=채팅 버블+status+item_button(본문이 match 정규식과 일치하는 항목에만 붙는 선언형 버튼 — label/action/refresh, 캡처 그룹은 `{match1}..{matchN}` 필드로 액션 템플릿에 공급. 계약은 매니페스트 데이터 — 예: 게시판 창고 소개의 창고이웃 등록), form=편집 필드+저장, editable_list=행 CRUD, map=leaflet 지도, calendar=월 그리드, group=파티션 콤비네이터(`by` 키 템플릿으로 items를 나눠 그룹마다 내부 `view:` 재귀 렌더 — table:groupby(집계)와 달리 멤버 유지, 뷰-계층의 groupby), blocks=**문서 IR 렌더**(heading/paragraph/list/table/quote/code/divider/image 블록 배열을 문서로 — `[self:read]{blocks:true}`·`[table:structure]` 출력 직결. 표현 언어 층위 조항의 "정적 표현 원자 공유": 페이로드 IR의 읽기 전용 부분집합이 표면 언어에도 그대로 옴).
- **engine 뷰 + selection/saved 이벤트(2026-10-05, [앱 구성 재계획](../../docs/APP_COMPOSITION_ON_IBL_PLAN_2026_10_05.md) §3-c):** `type: engine` 은 외부 편집 엔진 표면을 **작업 공간 자료**(`ref: '{data.resource}'` — `[self:workspace]{op:"open"}` 의 반환)로 바인딩한다. 어떤 엔진(ONLYOFFICE·RHWP·원문 textarea·시트)을 띄울지는 자료의 capabilities 가 정하고 선언은 모른다. `'on': {selection: …, saved: …}` 로 사용자 조작을 흘린다 — selection(선택 고정: `$sel` JSON selector·`$start/$end/$text`·`$sheet/$range`·시트는 `$table`(선택 값 2차원, 10,000셀 상한)·`$text`(같은 범위 TSV)·`$resource/$revision`), saved(원본 저장: `$resource/$revision`). 템플릿이 `keep` 이면 재조회 없이 $변수로만 남기고 이후 ai_dock·버튼·폼 액션이 쓴다(ai_dock 의 action 이 `$sel` 을 받는 길). engine 뷰는 `ai_dock: {action, modes, placeholder}` 를 직접 가질 수 있다 — 캔버스 아래 독이 같은 페이로드(`$text` 는 선택, 없으면 글 전체)와 `$dock` 을 넘기고, 돌아온 본문은 엔진이 사람의 편집으로 캔버스에 넣는다(원문 엔진). 시트 엔진(2026-10-07, [스프레드시트 앱 재설계](../../docs/SPREADSHEET_APP_ON_IBL_PLAN_2026_10_07.md))은 같은 독을 엑셀의 Copilot 자리(오른쪽 작업창)에 그리고, 값·수식 2차원이 돌아오면 바뀌는 셀을 미리보기로 보인 뒤 반영한다 — 기본 엔진은 브라우저 안 격자(Univer, 서버 없음), 차트·피벗·그림이 있는 통합문서만 ONLYOFFICE. 승격 4기준: escape 3개(문서·한글·시트 편집기) 은퇴 ✓ · 통화(resource) 소비 ✓ · 3표면(원격·폰은 열람 강등) ✓ · 레이아웃 아님 ✓. 코드 엔진(2026-10-07, [코딩 앱 재설계](../../docs/CODING_APP_ON_IBL_PLAN_2026_10_07.md))은 코딩 프로젝트(폴더 하나)를 문서처럼 연다 — 상단 탭 셋(목표 문서·코드 파일·실행), 목표 문서 캔버스 아래 같은 독. AI 코딩은 엔진이 `[others:delegate]{scope:"system", role:"coding"}` 한 문장으로 실행 에이전트에게 맡기고 접수증을 `[self:task]` 로 지켜본다; diff·도구 카드·승인 단추는 없고 기록(save=커밋)·되돌리기(restore)가 안전이다.
- form 필드 11종: text / select / toggle / textarea / images / date / time / datetime / recurrence / folder / files
- ★위 두 어휘 줄은 빌드의 **뷰-어휘 문서-동기 가드**가 코드 선언(`APP_VIEW_TYPES`/`APP_FORM_FIELD_TYPES`)과 자동 대조 — `new_action_checklist.md`의 같은 줄과 함께, 뷰 어휘 변경 시 두 문서를 같이 고쳐야 빌드 통과.
- 표시 템플릿 `{path|filter}` — 필터: round/num/abs/arrow/`opt:앞,뒤`/`trunc:N`. 드릴 응답엔 클릭 행이 `_item`으로 주입.
- **표면 바인딩 — 액션 템플릿은 치환하지 않는다 (2026-10-05 개정 ①, [설치 목록](../../docs/APP_COMMON_FOUNDATION_GAPS_2026_10_05.md) §1-①):** 블록마다 `edition: 2` 를 선언하면 렌더러(데스크탑·원격·폰·포털·회원 앱)가 템플릿 **원문 그대로** + `inputs`(제공 값, 타입 보존) + `declared_inputs`(템플릿이 참조하는 이름 전부)를 `/ibl/execute` 에 보낸다. 템플릿은 판본 2 프로그램이다 — `$key`=상단 입력·폼 필드·compose(`$text`)·ai_dock(`$dock`)·뷰-이벤트 페이로드(`$lat`·`$sel`…, keep 규약으로 잔류), `$item.필드`=행·드릴 컨텍스트 레코드(구형 `{필드}` 의 자리), `$principal`=보고 있는 주체 `{kind, level, id}`(서버가 매니페스트에 요청마다 붙임 — 읽기 전용 표시·분기용, 판정은 서버 문맥의 principal), 문자열 안 보간은 `f"…${key}…"`, `[fn:이름]` 호출 가능. **미지정 규칙**: 빈 값(`''`/null)은 표면이 `inputs` 에서 빼고 `declared_inputs` 에만 남긴다 → 호출 인자 자리면 그 인자가 **생략**(핸들러 기본값이 산다, 구형 "빈 입력=인자 삭제"와 같은 뜻), f-문자열 보간이면 빈 문자열, 그 밖의 자리는 `UNSPECIFIED_INPUT` 거절. 명시 `null` 은 값이다. 검증기(`validate_app_blocks`)는 edition 선언 필수·현행 파서의 문법·입력 이름·`$item` 사용을 보고, `--check` 의 **판본 2 앱-템플릿 가드**가 전 템플릿을 판본 2 컴파일러로 검사한다(입력은 Unknown, 미등록 `[fn:]` 은 경고). `@hub` 노드 지정은 판본 2 도 받으므로(위 '조합 연산자') 지도·정기보고·신문도 판본 2 다. **`edition: 2` 만 유효하다** — 모든 블록이 넘어간 같은 날 구형 `$key`/`{필드}` 문자열 치환(`buildAction`/`rowAction`·포털 인스턴스 역대조·회원 해소기 치환 분기)은 은퇴했고, 검증기는 `edition: 1`·선언 누락을 거절한다. 판본 1 파이프 축약(`| sort:`)은 `>> [table:sort]/[table:take]` 조합으로 쓴다. 판본 2 의 `[self:read]` 는 Document{text,blocks,data} 를 돌려주므로 blocks 뷰는 `from: blocks`, JSON 원장은 `.data`(봉투 `{items,count}`)로 읽는다. 기계 변환기 `scripts/migrate_app_templates_edition2.py`.
- 리스트 프리미티브의 `from: "."` = 응답 자체를 1행으로 (단일 객체 응답에 행 버튼 달기 — 예: 신문 생성 결과에 "띄우기").
- **select 입력 2종:** ①정적 `options: [{value,label}]` (IBL 호출 없음 — 시/도·유형 등 고정 목록) ②동적 `options_action`+`options_from` (IBL로 옵션 조회; 응답이 배열이면 option_value/option_label로, 딕셔너리 `{이름:코드}`면 자동 entries 정규화). **종속(cascade):** options_action 안에 `$형제키`를 쓰면 그 형제 select가 바뀔 때 자동 재조회 — 예: 구/군 `options_action: '[sense:realty]{op:"codes", city:"$province"}'` 가 시/도 선택에 따라 갱신. 실거래가 계기가 시연.
- **경로 입력 `browse`:** text 입력에 `browse: "<작업 공간 기준 폴더>"` 를 달면 데스크탑은 그 폴더에서 시작하는 OS 파일 창으로 경로를 고른다(그 외 표면은 글자 입력 그대로 — 새 입력 타입이 아니라 text 의 속성). 문서 앱 "열기"가 시연. 접힌 계기 메뉴(캔버스의 ⚙)에서 입력 있는 탭을 고르면 화면을 옮기지 않고 작은 창에서 입력을 받아 실행하고, 성공했을 때만 결과로 화면을 바꾼다.
- **인터랙티브 지도 — `map` 프리미티브 + `on:` 뷰-이벤트(2026-06-29):** `type: map`은 봉투(`from: map_data`의 center/path/origin/destination)와 마커 리스트(`markers: items`)를 leaflet으로 그린다. `on:` 맵으로 *사용자 조작을 액션으로* 흘린다 — `moveend`(지도 팬/줌 → `$lat/$lng/$radius` 주입해 재조회, 위치 입력박스 대체) / `marker_click`(마커 클릭 → IBL 템플릿 재조회 `$id/$name/$lat/$lng/$url`, **또는** `{stream: true}` = 마커 url 을 HLS 영상 오버레이로 재생, CCTV). 상호작용도 선언이다 — 표면별 코드 0. **★YAML 함정:** `on:`은 따옴표 필수(`'on':`) — 무인용은 YAML 1.1 불리언으로 파싱돼 무시된다(체커가 RED 로 차단).
- **결과-필드 동적 필터 — `filter`:** ①정적 `filter: {items: [{label,value}], key}` = 칩 클릭 시 그 값으로 *재조회*. ②동적 `filter: {from_field: <필드>}` = 결과 items 의 그 필드 distinct 값으로 칩 자동 생성 + **클라이언트 측 거르기(재조회 없음, 같은 결과 내 필터)** — 지도 마커·목록 동시 거름. 상권(category)·검색 결과 분류 등. 둘은 상호배타(체커 강제).
- 탭 계기는 여러 액션이 같은 `instrument:` id + `mode:` 이름 공유 (예: performance+exhibit → 문화공연, youtube의 검색·재생 → 유튜브 뮤직). 노드가 달라도 병합된다.
- **리모컨 의미론(2026-06-11 사용자 결정):** 부작용이 집 PC에서 일어나는 계기(라디오·유튜브뮤직 재생, 신문 띄우기)도 원격 노출 OK — `note:`로 "집 PC에서 실행됩니다" 경고만 명확히. 폰-로컬 실행은 폰 네이티브 배포의 일이므로 섞지 말 것.
- `GET /launcher/instruments`가 app: 블록을 모아 계기 매니페스트로 자동 파생 (api_launcher_web._derive_instruments).
- 정합성은 `build_ibl_nodes.py --check`의 `validate_app_blocks`가 정적 차단 (참조 액션 실존·$key↔inputs·view 어휘·계기 그룹·템플릿 판본) + 판본 2 앱-템플릿 컴파일 가드.
- app: 블록은 에이전트 프롬프트에 직렬화되지 않는다 (프롬프트 비용 0) — 에이전트가 호출하는 어휘가 아니라 표면이 읽는 선언이다.
- 전체 어휘 명세: `docs/REMOTE_APP_GENERIC_RENDERER_PLAN.md`.

---

## IBL 건강 유지·확인 시스템

IBL은 단순하다 — 액션 한 항목 = **세 얼굴(src 정의 ↔ tool.json 스키마 ↔ handler 구현)이 일치**하고, 자기 `returns:` 역할의 통화 계약을 지키는 것. 그래서 건강도 단순하게 — **어휘를 쓸 때 만들고, 커밋 때 강제하고, 하루 한 번 회귀 그물로 확인.** 폴링 sweep도, AI 턴도 없다(전부 AI 0). (2026-06-27 단순화)

### 건강의 두 종류

| 종류 | 무엇 | 언제 변하나 |
|------|------|------------|
| **구조 건강 (정적)** | 세 얼굴 정합 + `returns:` enum + fixture 완전성 | **어휘를 쓸 때만** (편집 안 하면 안 깨짐) |
| **행동 건강 (실행)** | 좋은 파라미터 하나로 실행 시 유효한 통화를 내는가 | 외부 의존(API·키·네트워크) — 실사용 시 드러남 |

### 검사는 두 군데에서만 돈다

1. **커밋 시 `scripts/build_ibl_nodes.py --check`** (pre-commit 훅, AI 0, 즉각) — 어휘가 변하는 유일한 순간을 막는다:
   - 삼각 정합: `src.tool` ↔ tool.json name, `src.ops` ↔ op.enum/default ↔ handler `_OP_DISPATCHERS`(AST)
   - `returns:` 필수·enum(`items|transform|scalar|effect`)·transform 정합
   - **fixture 완전성**: `returns: items|scalar` 액션은 `data/ibl_fixtures.json`에 fixture 또는 exempt(사유 명시) 필수 → **신규 액션이 검사망을 못 빠져나가고, 삭제 시 고아 fixture도 잡힌다.**

2. **하루 1회 `scripts/ibl_health_check.py`** (`run_daily_health_check`, AI 0, 수 분) — 그 정적·행동·흐름 검사를 회귀 그물로 한 번 더:
   - **§1A 정적**: `--check` 호출
   - **§1B 통화(fixture)**: `data/ibl_fixtures.json`의 "올바른 파라미터 예 하나"를 라이브 실행 → items 통화 유효성 단언 (GREEN/YELLOW/RED)
   - **§1C 골든 파이프**: 고정 파이프 몇 개를 돌려 `>>` 흐름 단언
   - RED면 알림 한 통(notification). GREEN이면 끝. self_checks 테이블에 기록 → x-ray 노출.

위 둘은 *구조·행동*을 본다(AI 0). 그러나 `description:` 산문은 자유 자연어라 동작이 바뀌어도(예: 통화 records/table→items) 설명이 조용히 stale해진다(좀비 어휘). 그 빈틈은 세 번째 검사가 메운다:

3. **주 1회 `backend/cognition/ibl_description_audit.py`** (`run_maintenance_bundle` 합류, 카덴스 게이트) — `--check`의 *의미* 판:
   - **결정적 교차참조**(AI 0): 설명이 가리키는 `[node:action]`이 실재하는지. 끊긴 참조(개명·삭제된 액션을 가리킴)를 LLM 없이 잡는다.
   - **의미 드리프트**(경량 LLM, role=background): 도구의 기존 봉투 계약 앵커(`_VOCAB_ANCHOR`, 언어 전체의 값 타입과는 별개)에 비춰 각 설명이 ①옛 통화 어휘 ②returns/op와 모순 을 쓰는지 플래그. *교차참조 존재 검사는 LLM에 안 맡긴다*(결정적 검사가 더 정확). 경량 모델이라 오탐 꼬리가 있어 — 구조 `--check`가 커밋을 *막는다*면 이건 self_checks에 *깃발만 꽂고*, 판단·수정은 사람.

### fixture — 행동 건강의 단일 진실 소스

`data/ibl_fixtures.json`이 액션별 **"올바른 파라미터 예 하나"**를 담는다. "좋은 입력 하나로 제대로 돌면 정상"이라는 원리 — AI가 파라미터를 추론할 필요가 없다(사람이 한 번 큐레이션). `--check`가 완전성을 강제하므로 어휘 생성·삭제 시 fixture 한 줄이 *권고가 아니라 게이트*다.
- **effect**(부작용)는 정기 실행 불가 → fixture 면제, 구조검사만.
- **transform**은 골든 파이프(§1C)로 흐름 검증.

### 라이프사이클 (어휘를 만들·고치·지울 때)

가이드가 절차를 나르고, `--check`가 빠질 수 없는 부분을 강제한다:
- **생성**: `data/guides/new_action_checklist.md` — 0.5단계(역할·통화 계약) + 2.5단계(fixture 한 줄 추가).
- **인자 표면**: 실행 뒤 `scripts/ibl_param_sweep.py`가 관측 인자 표면을 갱신한다. 계약 조회(`describe`)로 설명·인자·반환을 확인한다.
- **라이브 반영**: `build_ibl_nodes.py`가 중앙 레지스트리·tool.json·문서 마커를 파생한다. `/packages/reload`는 `handler.py`만 교체하므로 미분리 `tool_*.py`·서브모듈 변경에는 백엔드 재기동이 필요하다. 에이전트 턴이 고친 패키지·어휘 원천은 `[self:patch]{op:"apply"}`로 확정한 뒤 세대 교체로 운영에 오른다(재기동 없는 부분 게시 경로는 2026-12-03에 없앴다 — [한 길 설계](../../docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)).
- **삭제**: `data/guides/action_removal.md` — src·tool.json·handler·**fixture** 줄 + 건강기록 정리.
- 절차서·처리 플레이북: `docs/IBL_MAINTENANCE_MANUAL.md`.

### 수동 점검

- 조종실의 **🩺 건강 확인** 버튼 → `POST /world-pulse/ibl-health-check`(동기) → §1A/§1B/§1C 결과 표시.
- 또는 직접: `python scripts/ibl_health_check.py` (단독 실행, 외부 인프라 비의존 — 레지스트리 + `/ibl/execute`만).
- IBL 액션으로도: `[*:self_check]` = `run_daily_health_check`.

---


## 이전 실행 의미의 기록

구형 변수 치환·자동 통화 추출·실패 뒤 계속 실행·함수 자유 슬롯의 기록은
[저장 프로그램 참고](../../docs/compatibility/ibl_legacy_system.md)에 보존한다.
그 문법은 이미 저장된 원문을 해석할 때만 사용한다. 새 작성 교재와 모델 프롬프트에는 주입하지 않는다.


## 실행 중 부분 조향

`[self:task]{op:"status"}`로 `kind:ibl_run` 접수증의 현재 경계·판본·입력 계약을 조회하고,
`op:"steer"`로 다음 읽기·순수 호출 또는 아직 시작하지 않은 쓰기에 개입할 수 있다.
반복·병렬·공유 함수의 경계는 열린 실행 scope로 구별하며, 아직 해소되지 않은 입력은
`unresolved_until_boundary`로 표시한다. 미래 호출을 미리 실행해 인자를 추정하지 않는다.
순수 이름 함수의 미시작 호출은 인자만 사용하는 순수 본문으로 교체할 수 있다.

**실행 중인 부분**(2026-12-17). 읽기·순수 계산·모델 호출로 된 이름 함수와 관용구의 호출 한 번,
`&` 가지 하나, `[table:each]` map 행 하나를 중첩 경로까지 구별한다. `progress.parts.joins`에서
묶음과 부모를 보고 `status`의 `view`로 입력·원안·자료를 읽는다. `steer`의 `protocol:"ibl-part/1"`
요청(`hold`→`propose`→`resolve`)은 선택한 부분의 반환 또는 합류를 보류하고 원안이나 후보를 같은 자리에 넣는다.
`at:"next_boundary"`는 해당 순차 경로의 다음 조향 가능 호출 전에 인자나 순수 함수 본문을 바꿀 수 있다.
해당 호출이 없으면 반환할 때 기다린다. 기존 부품 완료 검사는 선택한 결과에 적용한다.
반환 보류로 멈추면 `part_context`로 별도 읽기·물음·소유한 과제 위임을 연결한다.
`propose`의 `source_ref`·`source_path`·`field`로 보완한 칸에 새 근거를 붙인다. 응답과 읽기 원문을 구분한다.
합류 후 `view:{impact:true}`로 묶음, `view:{part_id,impact:true}`로 실제 후속 계산과 외부 효과를 본다.
모든 결정이 합류하고 호출·정의까지의 원문과 효과 의존성이 보존되면 순수 후속 계산의 `repair`가
부분 이력까지 검사하고 계승한다. 계승 중 새 외부 호출은 허용하지 않는다.

미결정 부분은 `PART_PENDING`으로 양보한다. 독립된 병렬 가지는 계속 배정하며 순차 의존 작업은 기다린다.
결정 뒤 같은 원장에서 이어간다. 쓰기가 있는 본문, 이미 전달한 결과, 실행 중인 단일 호출 내부는 바꾸지 않는다.

쓰기 대상 변경은 선언 자원을 해소한 범위 안에서만 허용한다. 병렬·병렬 each 안에서는
모든 상위 병렬 입장 범위를 보존하며, 완료·효과 불명의 호출은 조향으로 재실행하지 않는다.
적용 인자·본문·호출 좌표와 효과 영수증은 같은 실행의 재개 및 검증된 정의 수리에 이어진다.
조향은 저장된 함수 정의 자체를 개정하는 연산이 아니다. 요청 형식·CAS·지원 경계는
[접수증 가이드](../guides/task_receipts.md)와 [언어 경계 계약](../../docs/LANGUAGE_BOUNDARY_REPAIR_DESIGN_2026_11_02.md#17-최종-지원-계약과-설계-인수)을 따른다.

## 실행 중단과 재개

승인 요구와 `self:task wait`의 `suspend:true`는 도구 실패와 다른 중단이다.
반환에 `suspended`, `waiting`, `resume`, `task_ref(kind:ibl_run)`가 있다. 승인은
실행 ID·호출 위치/순번·해석 인자·주체에 결속하며 화면이 각 호출을 확인한 뒤 같은 실행을 재개한다.
주인의 작업 대기는 자식 종료 뒤 백엔드가 자동 재개하고 재기동도 넘는다. 승인·회원 실행은
자동 허가하지 않는다. 코드·입력·의존·권한 변경은 기존 resume을 거절한다.


현재 IBL은 외부 호출 전후 영수증을 디스크에 보존한다. 반환된 `resume:{run_id}`를
동일한 `code`, `inputs`와 함께 보내면 완료한 호출의 값·실패·근거를 재사용하고 미실행 부분을 진행한다.
같은 인자의 반복 호출도 함수·반복·병렬 위치로 구분한다. 확인된 실패의 재개는 그 실패를 다시 보여주며,
실패한 읽기를 새로 시도하려면 별도 프로그램을 명시적으로 작성한다.
소스·입력·연결된 정의·도구 구현·주체·프로젝트·권한이 바뀌면 재개를 거절한다.
영수증 없이 실행 시작만 남은 외부 작업은 `EFFECT_UNCERTAIN`이며 자동 재실행하지 않는다.
취소 후 finally가 외부 정리를 시작한 실행도 재개를 거절한다. 외부 효과의 exactly-once 보장은 아니다.
기존 결과를 복원하는 계산도 실행 예산 안에서 진행하므로 무한 계산·행 상한 우회 수단은 아니다.
회원의 실행 기록은 기존 사적 세션 저장소에만 두며 세션 삭제·서버 재기동 시 기존 개인정보 수명대로 폐기한다.
주인 실행 기록은 백엔드 재기동을 넘는다. 상세 결과 열람은 read_result를 사용한다.
같은 턴의 읽기 발견은 세 시점에 이뤄진다. 먼저 쓰기 없이 온전하게 새로 읽은 실행은 `continuation.read_sources`에 액션별 호출 수를 최대 5종까지 싣는다. 다음 프로그램의 선택적 검사(`check:true`)는 같은 턴·작업공간·권한에서 같은 액션·대상·고정 인자를 쓴 앞선 실행을 `read_candidate`로 최대 하나 제시한다. 최근 6시간의 원장 최대 64개를 살피고, 쓰기 이전 후보와 미완료 자료는 추천에서 제외한다. `matching_inputs`는 일치하는 서로 다른 입력 수다. 실제 적중은 실행기의 계약·인자·권한·파일 지문 검사에 달려 있다. 이전 시점이 적합할 때만 `reuse_args`를 요청 최상위에 합친다. 검사 후보는 `models:false`를 포함하고 실행 인자에 자동으로 합쳐지지 않는다. 마지막으로 재조회 후에는 아래의 `already_read`를 볼 수 있다.

재개는 같은 프로그램의 계속이고, 재사용(`reuse:{run_id}`)은 다음 프로그램(고친 것이든 다른 함수로 새로 짠 것이든)이 앞 실행의 읽기 영수증을 쓰는 증분 실행이다 — 둘을 함께 쓰지 않는다. 재사용 키는 액션·인자·선택된 계약(도구 구현 포함)·호출 의존성·코어 실행 의미의 지문이며 프로그램 원문 지문을 포함하지 않는다. 후보는 성공 영수증 가운데 선언 효과가 `read_external`이거나, 효과 미상 어휘는 부작용 해소 규칙(`ibl_ops.op_side_effect`, 안전 분류·dry-run·건강검진과 같은 한 벌)이 그 op에 '없음'이고 내부 모델 호출·스크립트가 아닌 것이다. 현재 실행의 쓰기 자원과 겹치는 이후 읽기는 과거 영수증을 사용하지 않는다. `read_resources`·`write_resources`의 공통 충돌 판정으로 정규 경로·상하위 경로·심볼릭/하드 링크를 대조한다. 자원 미상·해소되지 않은 효과는 전체 읽기를 제외하며, `model` 단독 효과는 상태 변경으로 세지 않는다. 재사용한 호출은 새 실행의 요청 지문으로 새 저널·recordings에 완결 영수증을 남겨 그 실행의 resume/reuse/replay를 지원한다. 진행 중인 실행의 영수증은 빌리지 않는다(`REUSE_BUSY`). 원 실행에서도 쓰기 자원과 겹치는 이전·동시 읽기는 후보에서 제외하고, continuation에 상태 변경 가능 여부·안전한 읽기 수를 신고한다. `reuse` 없이 돈 실행의 읽기가 같은 턴(대화 턴, 없으면 작업)의 앞 실행 영수증과 재사용 조건 그대로 맞으면 `continuation.already_read`에 `[{run_id, calls, actions}]`로 신고한다 — 그 실행을 `reuse`에 넣었다면 다시 부르지 않았을 호출 수다. 쓰기가 있었던 실행에는 싣지 않고, 그 뒤 같은 턴의 다른 실행이 겹치는 자원에 쓴 영수증은 견주지 않는다. `read_exclusions`에는 제외 원인(`unknown_write_resources`/`overlapping_write`)·쓰기 호출 ID·액션·위치·제외 호출 수를 원인별 최대 20건과 전체 그룹 수(`read_exclusions_total`)로 남긴다. `per_run:true`인 시계·파일 탐색(`self:list/file_find/grep`)·연결 목록과 원격 현재 관측(`self:limb`, `limbs:guestpc`의 읽기) 호출은 새 실행에서는 재사용하지 않으며 같은 실행의 resume만 기록 값을 복원한다. 탐색은 새 파일과 이전 불일치 파일까지 다시 확인하고, 변하지 않은 개별 파일 읽기는 내용 지문으로 재사용한다. check는 핸들·잠금·문맥·동일 실행 지문을 읽기 전용 검사한다. 입력값만 사용하는 `model` 단독 효과에 `model_reuse:{role}` 또는 `{provider,model}`을 선언하면 성공 모델 결과도 후보가 된다. 현재 `table:ai/brief/judge`가 선언한다. 재사용 키에 모델 설정·공급자 코드 지문을 포함하며, 호출 중 설정 변화·실패·동일 인자의 복수 모델 결과는 후보에서 제외한다. 모델 영수증 하나는 새 실행에서 한 번만 사용한다. 숨은 파일·세션 입력이 있는 도구에는 이 선언을 붙이지 않는다. `continuation.model_calls`와 `reuse.model_calls`가 모델 후보·재사용 수이며 과거 비용은 `original_model_usage` 증거로만 남긴다. 도입 기록: `docs/IBL_INCREMENTAL_EXECUTION_2026_09_26.md`, 현재 보강: `docs/IBL_SYSTEM_CONSOLIDATION_DESIGN.md`, 다른 프로그램 사이의 재사용과 `already_read`: `docs/READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md`.
재개 지문에는 실제 참조한 함수·하위 함수·도구 계약을 포함한다. 미사용 관용구 추가는 재개를 막지 않는다.
고정된 script id는 등록 정보와 Python의 로컬 import 폐포를 추적하며, 동적 선택·동적 로딩·셸/Node는
스크립트 사전 전체를 보수적으로 묶는다. 도구 패키지 내부는 하위 모듈을 포함한 패키지 구현 경계를 유지한다.
구판 함수를 참조한 실행의 재개·재사용은 거절한다. 과거 완료 결과 조회는 유지한다.

`POST /ibl/recover {run_id, project_id 또는 project_path}`는 같은 주체·프로젝트의 실행 상태,
생성·갱신·종료 시각과 마지막 영수증 위치를 조회한다. `running/completed/interrupted/uncertain/blocked`를
구분하며 `resumable`은 재개 자격 후보일 뿐 실제 소스·권한 검사 통과를 대신하지 않는다.
원래 ticket 조회 방식도 유지한다. 없는 핸들과 정리된 핸들은 `unavailable`, 재개 불가로 응답한다.

성공 반환한 실행은 폴백 등으로 원천이 불완전해도 `completed`이다. 원천 완전성은 저널·recover의 별도 `source_complete` 필드로 확인한다.
기존 일일 유지보수에서 **완료한 기록만** 30일 보존 후 정리한다. 주체·프로젝트 저장소별 512 MiB를
넘으면 완료 기록 중 오래된 것부터 정리하며, 실행 중·잠긴 기록·중단·결과 불명·정리 차단 기록은 남긴다.
보호 기록만으로 용량을 넘으면 초과 사실을 보고하고 강제 삭제하지 않는다. 오래된 상태 미표기 기록도
완료로 추정하지 않는다. 영수증에는 전체 값을 저장하며 정리를 위해 결과를 자르지 않는다.
빈 잠금 파일은 경쟁 실행의 잠금 분리를 막기 위해 유지한다. 회원 기록에는 이 보존 연장을 적용하지 않는다.

회원 AI도 현재 문법·inputs·check를 쓴다. 회원이 동봉한 새 함수와 과거 함수만 연결하며 주인 사전을 읽지 않는다.
원격 스크립트는 인증된 `/ibl/capabilities`와 `ibl-script-call/1` 계약을 확인한 뒤 원문 값을 전송한다.
회원 PC는 도우미가 광고하는 `ibl-script/2`를 확인한다. 이전 기기는 실행 전 업데이트 요구를 반환한다.
새 wire의 background, 회원 args_file, 직접 연결 불가 기기의 푸시 큐 전달은 현재 지원 범위에 포함되지 않는다.

최종 응답을 받기 전에 연결이 끊겼다면 기존 HTTP 티켓 recover의 `progress.resume` 또는
실행 궤적의 `ibl.checkpoint`에서 시작 시 발행한 run_id를 찾는다. 원래 코드를 새 실행으로 다시 보내지 않는다.

### 2026-09-27 도구 경계의 소수 숫자

기존 JSON 도구 인자는 Decimal의 십진 표기가 JSON 숫자 왕복 뒤 동일할 때 숫자 사본으로
전달한다. IBL 내부 값과 지문은 Decimal을 유지한다. 정밀도 손실이 있는 소수, 큰 정수,
Unit/Result는 인자 경로와 함께 거절하며 문자열이 필요한 경계에서는 text()로 명시한다.
비유한 수는 전송할 수 없다.

등록 스크립트 `python_libraries`의 직접 라이브러리 호출은 [가이드](../guides/python_libraries.md)를 따른다. 새 어휘는 추가하지 않는다.

### 미등록 파일 Script (2026-10-01)

`[self:script]{path:"~turn/분석.py",args:$자료}`는 제한 없는 로컬 주인 문맥에서 등록 없이
파일을 실행하고 결과 파일의 JSON 값을 이어 준다. Python은 stdin을 읽고, [Wolfram Language](../guides/wolfram.md)는
`.wl`을 셸에서도 독립 실행하며 마지막 인자의 JSON 파일을 읽는다. 등록한 `.wl`은 stdout에 JSON을 쓴다.
작성·부분 수정은 inputs Text와 기존 write/edit,
디버깅은 독립 실행부·일반 증거 파일·재현 CLI로 한다. stdout은 진단이며 값 누락은 실패다.
unknown 효과는 자동 재사용/재시도하지 않는다. 권한·재개·보존 계약은 [Script 가이드](../guides/script.md).

### 조합 검증 근거와 능력 후보 (2026-10-07)

파일 읽기 재사용은 mtime·size에 SHA256을 더하고 읽기 전후 변화를 검사한다.
`assert 조건, "실패 문구", {criterion_id:"C1",criterion_text:"합계 보존",scope:"입력 합계"}`의
리터럴 메타데이터는 조건식 지문·성패와 함께 `verification`에 남는다. 결과 값·프로그램·원천
지문을 결속하고 최종 평가기에 현재 기준 문구 일치·원천 신선도·값 일치를 별도로 제공한다.
passed는 그 조건의 검사 결과이며 저장 재독만으로 내용의 정답을 보증하지 않는다.

등록 Script·저장 함수의 재사용 후보를 인지 입력에 별도로 자동 주입하지 않는다.
필요한 부품은 기존 검색·목록·상세 조회로 찾고 check/run으로 적합성을 검증한다. 저장 함수는 소스·계약·의존 지문을
함께 저장한다. 실행 결과의 capability_usage와 회상 사용 기록은 실제 성공 호출과 이름 언급을
구분하며 품질 기여를 자동 추정하지 않는다.

`try`·`??` 안의 값 타입 오류는 실행 검사로 남겨 기존 복구 경로를 보존한다. 구문·이름·효과·권한 오류를 감추지는 않는다. 복구 문맥은 분석 요약의 키에 포함된다.

지원되는 저장 능력의 try/catch/finally와 `??`는 입력·하위 콜백에 적용하는 의미 관계로 저장한다.
상위 작성·검사는 하위 본문 없이 정상 결과·반환·복구 결과와 효과를 합성하며 도구를 실행하지 않는다.
복구 뒤 후속 문장은 보호된 본문 밖에서 적용하므로 그 문장의 실패가 앞선 catch에 잡히지 않는다.
실패 시점의 대입 상태는 성공 경로의 값으로 단정하지 않으며, `$error`의 부분 값·실패 근거와
catch 불가 종류·정리 실패 우선순위는 실행기가 보존한다. 임의 실패를 정적으로 제거하거나
복구 성공을 업무 완료 증거로 승격하지 않는다. 값 블록의 비지역 return은 정상 값/바인딩과
별도로 전달하며 대입과 후속 계산은 정상 경로에만 적용한다. fallback은 왼쪽의 부분 대입 후
실패를 보수적으로 반영한다. `case`도 선택값과 순서 있는 비교·가지의 관계로 저장한다.
선택값은 한 번 평가하고 첫 일치 뒤의 비교·가지는 실행하지 않는다. 불일치 경로만 다음 비교로
이어지며 else 없는 불일치는 Unit이다. 상위 검사는 하위 본문 없이 이 관계를 적용한다.
확정하지 못한 비교는 가능한 경로를 보존한다. 지원 밖의 형태는 명시적인 본문 검사 경계로 남는다.

## 부품 요구·병렬 자원·완료·수정 계승 (2026-10-27)

독립 함수의 `requirements`는 입력에서 추론한 요구와 조건부 여부를 기록한다.
`param_contracts`는 관측된 특수화이며 두 필드의 뜻을 혼동하지 않는다.
순수 조건에서 적용하는 미지 매개변수는 순수 콜백/Bool 반환 요구로 저장할 수 있다.
요구는 호출 분석 요약의 산출물로 저장하고 재사용 시 호출 문맥의 조건을 대입한다.
같은 입력의 무조건 요구가 충돌하면 독립 검사·저장에서 `REQUIREMENT_CONFLICT`로 거절한다.
분기·복구 경로의 요구는 조건부로 남긴다. 실제 인자를 적용할 때는 본문과 같은 검사기로 모순·효과를 검사한다.
필요하면 매개변수 뒤에 타입 계약 리터럴을 선언한다. 선언은 실행하지 않는다.

```ibl
[def:판정]($x:"Number", $p:{"$callable":{params:["Number"],result:"Bool",effects:["pure"]}}){
  return $p($x)
}
return [fn:판정]{x:2,p:($n)=>$n>0}
```

콜백 params 목록은 위치 인자, Record는 명명 인자다. Record 안의 필드, `{"$list": 계약}`,
`{"$result": 계약}`과 반환 콜백도 같은 구조적 명시 검사로 인자·반환·효과를 확인한다. 명시 요구는 `declared_requirements`에
표시하며 저장·describe·회상·개정 검사와 함수 입구가 같은 계약을 쓴다. 유한 구조 밖의
추론은 실행 검사/미확정으로 남긴다. 내부 Callable 반환은 유효하지만 공개 실행의
확정적인 전송 불가는 잎 효과 전에 `VALUE_PROTOCOL`과 값 경로로 거절한다. 전송 가능한
대안이 남은 Union은 실행 시 의무로 유지하며 실패 시 이미 일어난 실행·영수증을 보존한다.

`read_resources`·`write_resources`는 한 접근 요약을 사용한다.
check/describe의 `accesses`는 읽기/쓰기·자원 해소 상태·매개변수 관계를 같은 `ibl-access/1` 계약으로 표시한다. 정적 R/W·W/W 충돌은
컴파일에서, 동적 자원은 병렬 가지/each의 시작 전에 실제 바인딩으로 검사한다.
R/R과 독립 자원은 병렬성을 유지한다. 가지 안의 조회 결과가 다음 자원을 정해 전체
접근 범위를 확보할 수 없으면 순서를 명시한다. 개별 잎만 잠그는 트랜잭션은 아니다.
미선언/미해소 쓰기 자원은 기본 병렬 실행에서도 독립성 증명이 없으면 거절한다.
`composition:"ibl-composition/1"`은 기존 요청과 호환되는 표기이며 보장을 켜는 스위치가 아니다. 파일 별칭·상하위 경로·inode는
기존 자원 해소기를 사용한다. 판정 대상은 이 실행의 가지들이며 다른 프로세스를 잠그지 않는다.

요청 `completion`은 최종 값의 명시 완료 의무다. 예:
`[{id:"rows",predicate:"len($value)==2",sources:[{action:"sense:source",targets:{revision:"r1"}}]}]`.
위 action은 설명용 자리표시자다. 실제 어휘와 대상/판본을 선언한다. predicate는 $value를 받는
순수 Bool 식이며 실행 예산·취소를 공유한다. `scope:["필드",0]`을 지정하면 그 부분 값이
`$value`이고 그 부분 전체의 근거를 판정한다. 생략하면 판정식이 실제로 읽은 값·제어 근거를
사용하며, 상수 판정식은 반환값 전체의 근거를 사용한다. 원천 성공만으로 동등성을 추정하지 않는다. sources는 허용 원천의 대안이다.
봉투 `completion`은 의무별 satisfied/unsatisfied/undetermined, 조건/값 지문, 근거 참조를
보존한다. 업무 JSON의 complete 플래그는 증거가 아니다. 실패 감사 이력과 source_complete는
그대로 남고, 폐기된 시도/문장과 선택 결과의 의존 경로를 따로 읽는다. 명시 원천 호출에서
예약한 로컬 관측은 해당 의무와 호출 근거가 충족될 때만 확정한다. 계약이 없는 관측은
전체 실행의 기존 보수적 정책을 유지한다. Record/List/Result·지역/저장 함수·람다·명명 인자·
필드/get/unwrap·슬라이스/map/filter는 부분별 근거를 보존한다. 제어 조건과 미확정 쓰기는
삭제하지 않는다. 구조를 추적하지 못하는 변환은 전체 값 근거를 보수적으로 사용한다.

결과 참조는 검증된 원천 경로와 완료 봉투를 보존한다. 동일 predicate·sources·값 지문과
**원래 인증된 scope**가 맞을 때만 인증을 이식한다. 출력 위치·의무 id가 바뀌어도 이 조건은
같으며, 다른 원천의 우연히 같은 값은 인증하지 않는다. 업무 JSON은 인증을 만들지 못한다.
실행 실패 후 전송/완료 평가·최종화가 실패해도 `executed:true`·근거·기존 resume를 보존한다.
완료 평가 실패는 `undetermined`이며 실행 성공을 업무 충족으로 바꾸지 않는다.

필수 의무의 unsatisfied/undetermined는 감독·모델 도구 오류·앱/조종실/원격·폰의 결과 소비에서
미충족으로 다룬다. 명시 의무가 satisfied이면 감사 source_complete가 false여도 그 의무의
결과를 소비할 수 있다. 선택 의무만 있거나 의무가 없는 과거 봉투는 기존 원천 정책을 유지한다.
`allowIncomplete`는 필수 의무를 무시하는 옵션이 아니다. 완료 의무는 실행 요청의 업무 계약이며,
재사용 함수는 부분 값과 근거를 운반한다. 임의 의미 변환이나 함수 이름만으로 업무 충족을
자동 인증하지 않는다.

수정 재개는 기존 resume/reuse와 별개인 `repair` 요청이다. 먼저 수정 code·같은 inputs와
`check:true,repair:{run_id:"원 실행"}`로 계획을 얻고, 실행할 때
`repair:{run_id:"원 실행",plan_hash:"검사 결과의 repair.plan_hash"}`를 보낸다.
검사된 실행 계획에서 효과의 입력·계산·조건·호출 좌표를 보존하면서 결과만 만드는 순수 계산을
수정할 수 있다. 효과가 있는 함수 내부의 후속 계산과 전달된 콜백도 같은 의존 관계로 판정한다.
반환값이 뒤 효과의 인자·선택에 쓰이거나 앞 계산의 완료가 다음 효과에 필요하면 그 계산은 고정한다.
repeat·순차/여러 배치 each는 효과의 입력·항목·횟수·종료 조건·조기 반환 선택을 보존한다.
다음 회차의 효과에 쓰이지 않는 누적 결과·내부 후속 계산은 수정할 수 있다. 수정한 계산이 실제로
완료돼야 다음 회차로 진행하며, 앞선 회차의 완료된 효과는 영수증으로 재생한다. 아직 실행하지 않은
원래 회차의 호출도 검증된 반복 경계 안에서 이어 갈 수 있다. `check`의 `repair.new_effects`가
이 정책을 표시한다. 반복 뒤 효과가 결과나 전체 반복의 완료를 요구하면 그 계산은 계속 고정한다.
문장 if/else는 조건을 보존하고 가지 내부의 결과 계산을 수정할 수 있다. 조기 반환으로 끝난
가지의 결과는 다른 가지의 후속 효과 의존에 섞지 않는다. 다만 반환값이 호출자 쪽 효과에 쓰이면
그 계산도 고정한다. 합류한 값이 뒤 효과의 인자/조건이면 가능한 모든 가지의 계산을 보존한다.
try/catch와 `??`는 복구 효과를 선택하는 실패 원인의 계산을 보존하고, 복구 내부의 결과만
만드는 후속 계산은 수정할 수 있다. finally는 반환·실패에도 실행되므로 본문 결과와 독립적인
정리 효과는 재사용할 수 있다. 정리가 부분 대입 값을 읽으면 그 값의 가능한 계산은 고정한다.
완결된 읽기 실패는 원래 Fault로 재생하며, 실패한 쓰기·승인 대기·완료 불명은 자동 계승하지 않는다.
값 블록 안의 return은 현재 함수/each/병렬 가지 프레임을 끝내며, 대입·파이프·뒤 문장에는
정상 경로만 이어진다. 반환과 독립된 정리 효과도 영수증으로 재사용하고 결과만 만드는 계산은
수정할 수 있다. 반환을 블록 값으로 바꾸어 효과 경로를 바꾸거나, 호출자·정리 효과가 소비하는
값을 바꾸는 수정은 거절한다. 대상 미확정 콜백은 구현 전체를 보수적으로 고정한다.
`case`의 효과는 선택값과 그 가지까지 도달하는 앞선 비교·완료 계산에 의존한다. 이 의존은
고정하며 가지 내부의 결과만 만드는 계산은 수정할 수 있다. 앞선 비교 실패가 복구 효과를
선택하면 실패 원인도 보존한다. 반환 경로는 다른 가지의 후속 계산에 합류하지 않는다.
입력·권한·완료 계약은 계속 보존한다. 저장 함수 판본을
교체하는 repair는 새 `function_refs`를 명시하며, 성공한 CAS 뒤 같은 실행의 resume도 그 판본을 쓴다.
효과에 영향을 주는 순수 정의와 미확정 요약은 변경 가능 부분으로 취급하지 않는다.
원문 공백 변경은 구조 신원으로 대응하고 함수/반복 경로는 원래 실행 계보를 보존한다.
완료된 효과는 다시 실행하지 않는다. 검증된 반복 경계 밖의 미기록 외부 호출, 효과 불명,
실패/승인 대기 영수증, 부품·대상 변경, 반복 재정렬, 새 효과 삽입은 거절한다. 계획 지문/CAS와 기존 Journal
배타 잠금을 사용한다. 응답 유실 뒤 같은 repair 요청은 같은 계보를 복원한다.
계승은 과거 완료 사실이며 현재 외부 상태를 재검증했다는 뜻은 아니다.
현재 효과 의존 증명이 없는 과거 기록은 새 수정 계승 권한으로 승격하지 않는다.

표준 문법 개정 범위는 선택적 매개변수 계약·정의 소유 완료 선언과 `propagate` 내장 연산이다. 기능어 코어의 노드 집합과
`STANDARD_CORE_NODES` 경계는 바뀌지 않으며 새 어휘를 추가하지 않는다.


### 계층 상승의 공통 계약과 정의 소유 완료

`ibl-component/1`은 어휘·등록/파일/세션 스크립트 어댑터·함수·람다의 파생 계약이다.
입력 관계·효과/접근·실패·완료·수명·수정 조건과 선언/도출 출처를 함께 표시한다.
하위 계약은 참조 그래프로 유지하고, 검사 보고서에는 요약을, 함수 describe에는
`component_contract`와 의존 `components`를 제공한다. 미상 효과/반환을 가짜 pure/성공으로 바꾸지 않는다.

정의에 선택적인 `:{completion:[...]}`을 붙인다. 아래 원천 이름은 설명용 자리표시자다.

```ibl
[def:검증읽기]($id):{
  completion:[{id:"값",predicate:"$value > 0",
    sources:[{action:"sense:source",targets:{id:{parameter:"id"}}}]}]
}{ return [sense:source]{id:$id} }
```

계약은 상수 Record이며 검사·저장·describe에서 실행하지 않는다. 대상 템플릿의
`{parameter:"인자",path:["필드",0]}`는 해당 호출의 입력 경로에 대입한다. `scope`는 반환 부분 경로,
`required:false`는 선택 의무다. 원천 대안은 `sources`에 적고 복구는 기존 catch/fallback을 쓴다.
함수 호출에 진입할 때 의무가 활성화된다. 조건부 업무는 해당 분기 안에서 의무를 소유한
부품을 호출한다. 호출하지 않은 부품은 충족으로 세지 않으며, 같은 지역 id를 반복 호출해도
인스턴스를 합치지 않는다. 반환값을 버려도 시작한 필수 의무의 실패는 남는다.

`component_completion`은 호출별 판정을 담는다. 실행 success·원천 감사 source_complete와
구분하며 감독/HTTP·MCP/앱·조종실·원격 화면이 같은 필수 의무 정책으로 읽는다.
`component_certificates`는 실제 반환 부분에 붙은 런타임 증거만 내보낸다. 검증된 결과 참조를
통해 포장·이동할 수 있지만 동일 값의 다른 출처로 옮겨붙일 수 없다. 일반 JSON, wire에 넣은
자칭 인증, 이전 실행의 승인 토큰은 이 증거가 아니다. 내보내기는 2,048개 Binding 방문으로
제한하고 남은 경로는 `uninspected`로 남긴다. 생략한 부분에 새 인증을 만들지 않는다.

`propagate(값)`은 실행기가 만든 Err 또는 catch의 `$error`를 원래 code/kind/partial/근거로
재전파한다. Ok이면 그 값을 반환한다. `error_of`로 관찰한 동일 실패에도 실행 중 capability가
보존된다. 일반 Record·저장/전송 후 진단에는 재전파 capability가 없으므로
`FAILURE_CAPABILITY`로 거절한다. `unwrap(Err)`의 `UNWRAP_ERR` 의미는 유지한다.
권한·취소·예산·suspended·protocol은 catch/collect를 우회하지 않는다.

표시 관계도 현재 값에 묶인다. `_display.mirror_fields`는 후보 선언이며, 현재 items의 문단을
정확히 이은 본문과 일치할 때만 본문 표시를 접는다. 선택된 items와 행 메타데이터를 본문으로
대신하지 않는다. 필터·순서·내용 변경, 잘못된 선언, 비교 예산 초과는 두 값을 보존한다.
이는 표시 중복 판정이며 같은 원천/완료/재실행 허가의 증명이 아니다.

같은 실행의 수정 계승은 완결된 `read_external` 실패 영수증도 원래 Fault로 복원한다.
고정된 효과 접두부와 원천 복구 분기는 그대로여야 한다. 실패한 쓰기/model/unknown·승인 대기·
완료 불명·효과 증거 없는 옛 실패 기록은 자동 계승하지 않는다. 순수 계산은 재실행될 수 있다.

### 작업 제어 기능어 확장 (2026-11-06)

기존 기능어 `self:task`의 `control`은 프로세스 입력·EOF·인터럽트·터미널 크기 변경을 표현한다.
에이전트의 의도를 바꾸는 `steer`와는 별개이며 실행 종류별 어댑터가 지원 여부를 결정한다.
새 노드나 문법을 추가하지 않는다. 프로세스 시작·대화 복구는 등록 Script와 기존 `self:edit`·`self:workspace`를 사용한다.
`STANDARD_CORE_NODES`의 경계는 유지하며 계약·매니페스트는 self.yaml에서 파생한다.
