# IBL 조합 — 도구·문서·재개

[IBL 조합 본편](ibl_composition.md)(값·함수·병렬로 짜는 법)에 이어, 도구와 스크립트를 붙이고
문서를 읽고 결과 미리보기를 다루고 중단된 실행을 이어가는 법이다.
문법 전문: `data/common_prompts/fragments/12_ibl_only.md`.

## 도구·스크립트를 붙이는 법

로컬 파일의 증분 처리는 `[self:list]{path:$폴더,pattern:"sales_*.json",hash:true}`로
내용 지문을 상태와 대조한다. `file_find`도 `hash:true`를 받는다. `mtime`은 표시용이고
`mtime_ns`는 정밀 수정 시각(나노초 정수를 Text로 보존)이지만, 복사·복원으로 시각과 크기가 같아질 수 있으므로
그 경우까지 검출하려면 `sha256`을 비교한다. 기본 호출은 내용을 읽지 않는다.
`hash:true`는 선별한 일반 파일 **전체 바이트를 매번 읽는 비용**이 있고, 폴더 지문은 null이다.
읽기 실패·읽는 동안 변경은 실패로 알린다. 지문 미지원 기기는 요청을 성공으로 위장하지 않는다.
목록과 본문 읽기는 원자적 스냅샷이 아니므로, 변경 파일을 읽은 뒤 지문을 다시 확인하고
다르면 재시도 대상으로 남긴다. 바뀌지 않은 파일의 업무 파싱·기여분 계산은 건너뛰고,
영속 상태가 같으면 다시 저장하지 않는다. 실행별 진단은 별도 결과 파일에 둔다.


두 출처의 행은 목록이나 `{items:[...]}`를 그대로 인자로 전달한다.

<!-- example:join_time -->
```ibl
#!ibl edition=2
$매물 = [{id:"a",price:300},{id:"b",price:200}]
$관심 = [{id:"a",memo:"역세권"}]
$결합 = [table:join]{left:$매물,right:$관심,on:"id",how:"left",defaults:{memo:"미검토"}}
$행 = $결합 >> [table:each] { return $it }
$날짜 = [self:time]{format:"%Y-%m-%d"}
return {date:$날짜,items:$행}
```

`join`은 정확히 두 출처를, `merge/union`은 두 개 이상의 출처를 받는다.
`[$첫, $둘, $셋] >> [table:merge]{by:"id"}` 또는 `inputs:[$첫,$둘,$셋]`도 가능하다(이미 받은 값끼리는 `&`가 아니라 목록으로 묶는다).
이 세 도구의 결과도 `each/filter/sort/select/compute`에 그대로 전달한다. 명시적인 `.items` 선택도 가능하다.
`left/right`와 `inputs`(파이프 포함)를 함께 지정하지 않는다. 결과는 Record이므로 행은 `.items`로
읽는다. 실패한 분기를 건너뛰어 만든 결과는 부분 결과이며 `source_complete:false`를 유지한다.
`self:time`은 Text를 반환하므로 보고서 제목이나 파일 이름에 바로 쓴다.

병렬 결과는 가지 순서의 목록이다. `$r=문서읽기 & 날짜조회`처럼 서로 다른 형태도
고정 인덱스 `$r[0].text`, `$r[1]`로 꺼내 조합할 수 있다. 목록 리터럴·명시 입력·함수 전달·
목록 연결도 고정 위치의 타입을 보존한다. 동적 인덱스나 순서를 모르는 도구 결과는
원소의 공통 타입으로 검사하므로 모든 원소에 없는 필드를 무조건 읽지 않는다.

`join`의 오른쪽 동명 열은 `_2`부터 사용 가능한 접미사로 구별한다. 이름은 입력 전체의
열을 보고 한 번 정하므로 일부 행에서 왼쪽 필드가 없어도 오른쪽 열 이름이 바뀌지 않는다.
inner 결합의 희소 객체에서 없는 필드는 그대로 없고, 표형 입력의 생략된 후행 셀은 null로
채워 오른쪽 값이 왼쪽 열로 밀리지 않게 한다. `items:`로 표 봉투를 단항 변환자에 넘기면
기존 정규화 계약에 따라 객체 목록으로 바뀌므로 이후에는 `.items`를 읽는다.

`join`의 두 입력과 `table:reduce`의 입력은 객체 행이어야 한다. 잘못된 행이 섞이면
0 기반 위치를 알려주며 계산 전에 거절한다. 행을 몰래 버린 합계·결합 결과를 만들지 않는다.
`table:reduce`의 빈 입력은 `init`을 반환한다. 전체 합계는 `reduce($행,0,($합,$r)=>$합+$r.금액)`으로 쓴다.
`groupby`의 키는 필수다(`by:[]` 불가).

관계 키의 동등성은 레코드 원문 키 조회와 다르다. NFC/NFD 별칭으로 만든 집계와
`from_entries` 근거 색인을 연결할 때는 [업무 키 대응표](ibl_composition.md#문자열-동등성과-레코드-조회-키를-구별하기)를 양쪽에 적용한다.

`join`은 null·부재·빈/공백 문자열 키를 일치시키지 않는다. 업무에서 빈 문자열이 정상 코드라면
원래 열을 보존하면서 양쪽에 `lot_key:json([$r.lot])` 같은 별도 키를 만들고 그 열로 결합한다.
단순 구분자 연결은 코드 안에 같은 문자가 있으면 충돌하므로 쓰지 않는다. 실제 결측도 정상 코드로
바뀌지 않게 먼저 검사한다. 저장 후 재독 일치와 별개로 원자료 합계·행별 기대값을 대조해야
키 누락으로 생긴 0을 찾을 수 있다. 표시할 합계가 null이면 `text()` 전에 null 분기로 미확인을 적는다.

`groupby/dedup/rename/flatten/since/reduce/chunk/ai/brief/judge`도 파이프 입력을 받는다.
이 도구들은 기존 Record 반환을 유지한다. 예를 들어 집계 뒤 정렬은 다음처럼 연결한다:

<!-- example:unary_group -->
```ibl
#!ibl edition=2
$합계 = [{분류:"식비",금액:30},{분류:"식비",금액:20}] >> [table:groupby]{by:"분류",agg:{합계:["sum","금액"]}}
$합계.items >> [table:sort]{by:"합계",descending:true}
```

`chunk`는 평문·목록·봉투를 받아 `.items`로 덩이를 낸다. 빈 문자열·목록은 정상 0건,
`by:"chars"`는 평문·`text`·`field` 본문의 공백도 보존한다. items의 누락·빈 행은
생략 수·원래 인덱스와 `PARTIAL_SOURCE`로 신고하며, catch의 `$error.partial`에도 불완전 표지가 남는다.

`flatten`도 모든 중첩 목록이 비어 있으면 정상 0건을 반환한다. 목록이 아닌 행을 생략하면
`rows_dropped`와 `skipped_row_indices`로 원래 위치를 알린다. `field:"refs"`로 items 봉투를
자동 펼치거나 `field:"refs.items"`로 직접 읽어도 원천의 실패·절단 근거는 `row_honesty`에
남으며 `PARTIAL_SOURCE`로 보고한다. 목록 속 업무 행의 상태 필드는 원천 실패로 판정하지 않는다.

조건부 값이 숫자·문자열·Bool 중 하나여도 `f"${값}"`으로 표시한다.
목록과 문자열 중 하나인 값의 정수 인덱스도 각각의 계약으로 검사하며, 레코드의 동적 문자열 키는
실행 시 필드 존재를 확인한다. null·구조를 문자열로 몰래 바꾸거나 없는 키를 빈값으로 숨기지 않는다.

행 수는 반환 계약에 따라 센다. 목록은 `len($목록)`, `items`를 가진 Record는 `len($봉투.items)`다.
`len($봉투)`는 필드 수여서 행이 없어도 양수일 수 있다. 컴파일러의 `RECORD_LENGTH` 경고는
이 차이를 알리며 필드 수 계산을 거절하거나 행 수로 자동 변환하지 않는다.

`$r=[sense:search]{query:"..."}; $r.items >> ...`처럼 반환 계약에 맞게 명시적으로 연결한다.
`[self:script]{id:"등록이름",args:{...}}`는 기존 등록 스크립트도 직접 실행한다.
등록 id의 입력은 JSON(.wl은 마지막 인자의 파일, 그 외 stdin)이며 JSON stdout 전체가 값이다. `{items:[...],run:...}`이면 `$r.items`와
`$r.run`을 직접 읽는다. 문자열 JSON을 겹겹이 감싸는 workflow 우회는 필요 없다.
실패·부분 결과는 실행 경계에서 전파하고 원천 누락을 목록 길이로 추측하지 않는다.
미등록 계산: inputs→write/edit→`[self:script]{path:"~turn/분석.py",args:$자료}`.
기호 계산은 [Wolfram Language](wolfram.md)의 독립 .wl 파일도 같은 방식으로 연결한다.
stdout은 진단, 결과 파일은 값이다. 수정·재현·권한은 [Script 계약](script.md).

신규 관용구는 명시 `[def:이름](...){...}` 전체를 검사한 뒤 기존 workflow 저장 창구에
`edition:2,code:...`로 등록한다. 구형 저장 원문 자체를 조사할 때만
`docs/compatibility/ibl_legacy_language.md`를 읽는다. 새 작업을 구형으로 작성하는 지침이 아니다.

결과는 `value`, 상태는 `success/source_complete`, 진단은 `diagnostic/evidence`다.
보여 준 결과가 짧으면 `result_ref.read_args`로 필요한 필드만 읽는다. 상세 조회를 위해 원래 작업을
재실행하지 않는다.

### 결과 필드를 읽기 전에

반환 구조가 낯설면 `describe`의 `result_guidance`와 `check`의 `RESULT_ACCESS` 위치를 본다. 이 안내는 실행 전에 아는 조건만 다룬다.
- 긴 작업의 접수 응답은 `$v=get($s,"result");return $v == null ? $s.task_ref : $v`처럼 분리한다. 미완료면 같은 접수증으로 기다린다. 이미 보낸 명령을 다시 보내지 않는다.
- `[self:task]`의 대기가 끝나도 결과가 null일 수 있다. `[if:$t.result == null]{return $t}`로 상태와 실패 사유를 남긴 뒤, 결과가 Record인 작업에서만 `get($t.result,"output")`을 쓴다.
- `[self:body]`의 trajectory·trace에서 `path`는 선택적 Record다. `$p=get($tr,"path");return $p == null ? null : $p.text`로 글만 읽는다. 구조 전체를 표시하려면 `json($p)`를 쓴다.

## 프로그램 안에서 사람이 고르는 값

다음 프로그램을 어떻게 짤지 묻는 일에는 `ask_user_question`을 쓴다. 이미 짠 프로그램에 사람이 값을 넣으면 될 때는 다음처럼 한다.

<!-- example:ask_form -->
```ibl
#!ibl edition=2
$답 = [fn:물어받기]{title:"무엇을 살펴볼까요?",fields:[{key:"주제",type:"text",required:true}],within:"2h"}
return $답.주제
```

기한을 빼면 답이 올 때까지 기다린다. `context`에 짧은 글이나 후보 행을 넣는다. 반복 앞에서 `type:"select",multiple:true`로 한 번에 고르도록 하고 `options`에는 각 행의 고유한 value와 표시할 label을 넣는다. 미리 선택한 인자를 받는 함수라면 그 값이 없을 때만 묻는다. 앱 예시는 `data/instruments/templates/question.yaml`이다.

묻고 나서 다른 일을 먼저 하거나 기한·거절에 대비하려면 두 호출을 나눈다.

<!-- example:wait_form -->
```ibl
#!ibl edition=2
$q = [self:ask_user]{title:"표제",fields:[{key:"이름",type:"text",required:true}],within:"30m"}
$시각 = [self:time]{}
$r = [self:task]{op:"wait",ref:$q.task_ref,timeout:0,suspend:true} ?? {result:{이름:"미정"}}
return {title:$r.result.이름,started:$시각}
```

`??`는 취소·만료 외의 실행 실패도 받는다. 실패 원인을 구별해야 하면 catch에서 `$error.details.failure`를 확인한다. 답변과 위험 작업의 사람 승인은 별개다. 주인 실행은 자동 재개된다. 정의나 언어 구현이 달라져 재개할 수 없으면 `reuse:{run_id}`로 다시 실행한다 — 내용이 같은 질문은 다시 묻지 않고 앞 실행이 받은 답을 읽는다(거절·만료한 질문은 다시 묻는다). 답을 기다리던 자동 실행은 멈추기 전에 쓴 작업이 없으면 스스로 그렇게 다시 돌고, 쓴 작업이 있으면 다시 돌리지 않고 이어 돌리는 법을 알린다.

## 중단 뒤 이어가기와 문서 읽기

`result_ref.input_args`를 `inputs`에 넣으면 코드에서 `$입력`으로 쓴다(이름 변경 가능).
일부 값은 `path:["value","rows"]`로 선택한다. 여러 참조는 `{"반":[{"$ref":a},{"$ref":b}]}`처럼
목록·레코드에 둔다. `inputs:{"$ref":...}`는 이름이 없어 거절된다. 실패 실행 전체 대신
성공 가지는 `partial_reads`, 실패 가지의 불완전 자료는 `failed_partial_reads`를 쓴다.
`read_args`·`input_args`로 조회·재사용한다. `input_unavailable`이면 제한을 따른다.
순차 실패의 완료 호출은 `result_ref.completed_calls[].input_args`, 거절된 입력은
`request_inputs.input_args`로 재사용한다. 실패 호출 인자는 `result_ref.failed_calls[].input_args`,
생략된 참조 목록은 `calls_read_args`로 회수한다([Script 예제](script.md)). 마스킹·불완전성은 유지한다.
원문 판단이 필요할 때만 `read_result`로 읽는다. 그 `input_args`는 표시 페이지가 아닌 선택 경로의 전체 값이다.
`read_scope`는 이번 응답의 경로·문자 범위이고 `format:"text"`는 문자열 원문, `"json"`은 구조 값의 JSON이다.
`complete:true`면 하위까지 전달됐으니 재독하지 않는다. `next_read:null`은 중간 offset에서 읽은 끝 페이지일 수도 있다.

`check:true`의 `warnings`에서 `HUMAN_CONFIRM`을 확인한다. 승인 선언이 있는 호출의 위치와
연산을 알리고, op가 동적이면 `facts.requirement:"possible"`로 표시한다. 알려진 연산은
`"declared"`이며, 분기·반복 여부는 `conditional`·`visits_upper_bound`에 따로 남긴다.
방문 상한은 실제 승인 횟수가 아니다. 함수 호출 경로는 `facts.callers`로 구분한다.
검사는 도구·대상 존재 확인·토큰 발급/소비를 실행하지 않는다. 안내가 없어도 불투명한
스크립트 내부나 분석 예산 밖의 승인이 불필요하다는 뜻은 아니다. 실제 승인은 실행 관문에서 결정한다.

실행 응답의 `resume:{run_id}`와 동일 `code`·`inputs`를 다음 execute_ibl 호출에 보낸다.
`run_id`는 `resume`·`continuation.reuse_args` 안에만 있고 응답 최상위 칸은 없다(2026-10-27 실측).
재사용 수는 응답의 `reuse` 봉투(`reused_calls`·`skipped`)에 있다 — `receipt_reused`는 증거 사건 이름이지 봉투 칸이 아니다(2026-10-28 실측).
완료한 도구 호출은 저장된 값으로 복원한다. 반복의 같은 인자도 서로 다른 호출로 기록한다.
코드·입력·도구 구현이 달라지거나 외부 작업의 완료를 확인하지 못하면 재개하지 않는다.
`RESUME_DIVERGED`의 `details.changed/fingerprints`는 변경 차원의 지문이다. 옛 기록은 `dimensions_known:false`다.
취소 후 finally가 외부 정리를 수행한 경우도 새 작업 계획이 필요하다. 확인된 실패를 몰래 재시도하지 않는다.
회원 기록은 사적 세션의 수명을 따르고, 주인 기록은 백엔드 재기동 후에도 남는다.
같은 턴에서 읽기를 마치면 `continuation.read_sources`에 방금 읽은 액션별 건수(상위 5종)가 보일 수 있다.
같은 자료를 새 함수에서 가공해도 된다. 이전 시점의 자료로 충분하면 `continuation.reuse_args` 안쪽 키를 다음 요청의 **최상위**에 합친다.
이미 `check:true`로 검사 중이라면 `read_candidate`에 같은 액션·대상·고정 인자를 사용했던 앞선 실행 한 건이 보일 수 있다.
이때는 `execute_args`에 `read_candidate.reuse_args`를 합치면 읽기만 빌리고 모델은 새로 판단한다. 검사만으로는 재사용되지 않는다.
입력이 동적이면 후보가 없어도 직접 앞선 실행을 지정할 수 있다. 재사용을 위해 별도로 검사할 필요는 없다.
재사용은 실행 하나 전체에 적용된다. 현재 시세·화면·링크 상태나 명시적인 재확인이 필요하면 `reuse` 없이 조회한다.
같은 낱말·같은 인자의 읽기만 영수증에서 나오고, 지금 상태를 새로 봐야 하는 읽기에는 쓰지 않는다.
응답에 `continuation.already_read`가 있으면 방금 실행의 읽기 가운데 그 `calls`건은 같은 턴의 앞 실행(`run_id`)이 이미 읽어 둔 것이다(그 실행을 `reuse`에 넣었다면 다시 부르지 않았을 호출).
예를 들어 `reuse_args`가 `{"reuse":{"run_id":"이전 실행 ID"}}`이면 새 요청은
`{"code":"다음 코드", "inputs":{}, "reuse":{"run_id":"이전 실행 ID"}}`이다.
`continuation`이나 `reuse_args`라는 키로 감싸서 보내지 않는다. `/ibl/execute`는 미지 최상위 키를
HTTP 422로 실행 전에 거절하며, 응답 `detail`의 위치가 잘못된 키를 가리킨다.
파일 읽기 영수증에는 수정 시각·크기·SHA-256 내용 지문이 실리고 읽기 전후 변경도 검사한다. 같은 경로의 파일이 그사이 바뀌었으면 빌리지 않고
새로 읽으며 `reuse.skipped`에 `resource_changed`와 바뀐 경로를 남긴다(지문 없는 옛 영수증은 `freshness_unknown`).
웹·모델처럼 지문을 찍을 수 없는 원천은 종전대로 작성자가 신선도를 판단한다.
쓰기와 계약·인자·의존성이 바뀐 호출은 재사용하지 않는다.
`table:ai/brief/judge` 성공 결과도 입력·설정이 같으면 자동 재사용한다. `reuse.models:false`는 새 판단이다.
조건 변경과 무관한 의미 판단은 해당 원자료만 인자로 받는 함수로 분리한다. 변경된 참가자·예산 등은
계산 함수로 전달하고, 같은 토론·문서 판단에는 이전 실행의 `reuse`를 적용한다. 재사용 건수와 새 모델
호출을 확인하며, 판단 원문이나 지시가 바뀌었다면 옛 판정을 그대로 복사하지 않는다.
쓰기와 겹치는 이전·동시 읽기는 제외한다(자원 미상은 전체).
`self:list/file_find/grep`는 새 파일·이전 불일치 파일까지 발견하도록 `reuse`에서도 다시 탐색한다.
기존 목록 판본 자체를 사용할 때는 그 결과의 `$ref`를 명시한다. 바뀌지 않은 `self:read` 본문은 재사용한다.
`per_run:true`(시계·파일 탐색)는 새로 관측한다.
최신 자료는 새로 조회한다. `resume`은 실패도 복원한다.

### 조회 함수에서 일부만 받은 행

`[fn:후보]{} ?? []`에서 함수가 조회 한 건을 변수에 받고 곧바로 그 목록을 반환하면, 유효한 부분 행에도
원래 변환을 적용한다. 예를 들어 `$r=[sense:search_shopping]{query:"노트북"}` 다음에
`return map($r.items,($행)=>[$행.name,$행.price])[:5]`를 쓰면 받은 행에서 이름과 가격을 뽑아 최대 다섯 행을 남긴다.
행별 `map`·`filter`와 슬라이스가 대상이다. 추린 뒤 0행이어도 원천 전체가 비었다고 단정하지 않는다.

`source_complete`와 `incomplete_sources`에서 누락을 확인한다. 합계나 순위를 확정하기 전에는 누락을 해소한다.
이전 시점의 성공한 읽기를 유지해도 되면 재시도 요청에 `continuation.reuse_args`를 합친다.
병렬 조회에서 일치하는 성공 영수증만 빌리고 실패한 조회는 다시 실행한다. 호출 하나가 여러 대상을 묶었다면
그 호출 안에서 누락된 대상까지 자동 분리하지는 않는다. 이때는 조회 자리에서 `catch`로 `$error.partial`을
보관하고 빠진 대상만 요청해 합친다.

### AI 추출값의 결측과 타입

분류 뒤 필요한 갈래를 버리지 않는다. 요청이 확정 사항과 미해결 질문을 모두 요구하면 원문 ID와
적용 범위를 보존한 분류 결과에서 두 목록을 각각 만들고, 최종 파일에도 둘 다 있는지 확인한다.
저장 후 재독 일치만으로 요청한 내용의 누락을 발견할 수는 없다.

`table:ai`는 입력 열을 보존한다. `input_fields`는 **모델에 보낼 열**이며 반환에서 원문을
제거하는 옵션이 아니다. 요약을 후속 보고서에 넣을 때는 `fields` 또는 실행 뒤 `table:select`로
ID·출처 경로·판본/해시·요약·미확인점만 남긴다. 원문은 파일·결과 참조로 보존하고 다시 복사하지 않는다.
표시 필드만 줄이는 수정은 같은 모델 입력·설정이면 기존 성공 모델 결과를 `reuse`로 이어 쓸 수 있다.
실제 모델 재호출 여부는 실행 기록에서 확인한다.

`table:ai`와 `self:struct`의 `schema:"amount(숫자), label(문자열), active(불리언)"`는
각 필드를 `Number|Null`, `Text|Null`, `Bool|Null`로 검사한다. 괄호 안의 정확한 타입명
`Number/number`, `Text/text/string`, `Bool/bool/boolean`도 같고 `또는 null`·`|Null`을 덧붙일 수 있다.
그 밖의 설명·단위·날짜 형식은 타입으로 추측하지 않는다. 기존의 단일 자유 라벨도 그대로다.
명시된 타입과 다른 비null 모델 출력은 schema 오류이며 자동 변환·재호출하지 않는다.
원문에서 값을 확인하지 못하면 null이다. 숫자 선언은 값의 존재나 사실 정확성을 보증하지 않는다.
계산·보간 전에 `$n == null ? null : number($n)`처럼 같은 값을 직접 검사한다.
0으로 대신할지는 업무 기준으로 결정하고, 미확인과 0을 섞지 않는다.
`contract.covers[].required`는 중첩 응답의 **비null 필수 필드**이며 지시와 응답 검사에 함께 적용된다.
누락을 보존해야 하는 선택 필드는 required에 넣지 않는다. 같은 추출을 유지하려면 위의 `reuse`를 사용한다.

### 읽기·판정·반환을 한 프로그램에서 연결하기

본문 전체가 아니라 다음 결정에 필요한 검사 결과를 반환한다. 도구 오류는 빈 문서로 바꾸지 않는다.
아래 `complete`는 프로그램이 명시한 두 문서의 존재·비어 있지 않음 조건이며 내용의 정확성 검수는 아니다.
저장 성공을 검사할 때도 먼저 저장 결과의 경로로 다시 읽고 요청한 값과 비교한 뒤 완료를 보고한다.

<!-- example:document_completion -->
```ibl
#!ibl edition=2
[def:문서확인]($경로) {
  [try] {
    $문서 = [self:read]{path:$경로}
    return {path:$경로,confirmed:len($문서.text)>0,chars:len($문서.text)}
  } [catch] {
    return {path:$경로,confirmed:false,error:$error.message}
  }
}
$대상 = ["outputs/source-a.txt","outputs/source-b.txt"]
$확인 = $대상 >> [table:each] { [fn:문서확인]{경로:$it} }
$미완료 = $확인 >> [table:filter]{where:($행)=>not $행.confirmed}
return {complete:len($미완료)==0,checked:len($확인),missing:$미완료,checks:$확인}
```

실행 봉투의 `success:true`와 이 프로그램의 `value.complete:false`는 동시에 성립할 수 있다.
앞은 검사 프로그램의 실행, 뒤는 명시 조건의 달성 여부다. 실행 종료·응답 생성만으로 사용자 목표 달성을 주장하지 않는다.

`self:read`는 확장자/`format`에 따라 `.text`·`.blocks`·`.data`를 반환한다.
본문만 필요하면 `format:"text"`의 `.text`만 반환한다. 위치 탐색은 `output_mode:"files_with_matches"`로 좁힌다.
JSON은 `.data`(배열은 `.data.items`), CSV/TSV는 `.data.items`·`.data.table`(문자열 셀), XLSX/XLS는 `.data.table.rows`를 쓴다.
JSON 파일 첫 UTF-8 BOM 하나는 구조 파싱에서 인코딩 표식으로 처리하며 `.text`에는 그대로 남는다. 본문 안의 표식·줄바꿈도 보존하고, 중복 키·비유한 수·손상 JSON은 오류로 남긴다. 파일을 다시 인코딩하거나 원본을 덮어쓸 필요가 없다.
구조화 파일·오피스는 기본 전체 읽기다. XLSX/XLS의 `max_rows`(헤더 포함)와 문서의 `max_blocks`는 생략·0=전체, 양수=선택이다. 원문은 보존하고 표시만 제한하며 큰 값은 `result_ref`로 잇는다.
`.data.sheets`는 시트명이다. 부분 추출을 확인하며, 파일 부재는 `NOT_FOUND`다.
회원 AI도 같은 문법을 사용하며, 회원 기기에서 받은 자료와 정의만 사용한다.

최종 응답을 받기 전에 연결이 끊겼다면 기존 HTTP 티켓 recover의 `progress.resume` 또는
실행 궤적의 `ibl.checkpoint`에서 시작 시 발행한 run_id를 찾는다. 원래 코드를 새 실행으로 다시 보내지 않는다.

계약 조회는 `describe:["fn:이름"]`으로 저장 함수에도 쓴다. 오류를 고치려고 본문을 읽는 경우를 제외하면
입력·반환·효과·미확정 경계부터 확인한다. 파일 편집·grep·웹 검색·크롤링도 현재의 명시 계약을 제공한다.
grep과 search/crawl의 결과는 Record이므로 목록 조합에는 `.items`, 본문에는 계약에 있는 `.text`를 명시한다.

`describe`는 호출 계약·효과·완료 조건을 유지하며 내부 부품 그래프·기호 분석·검사 상세는
`detail_fields`와 같은 판본의 `result_ref`로 제공한다. 세부 진단이 필요할 때만
`read_result:{id:result_ref.id,path:["components"]}`처럼 해당 필드를 연다.
여러 계약의 묶음이 전달 한도를 넘으면 최상위 `result_ref.paths`에서 필요한 액션의 경로를
선택해 읽는다. 본문을 다시 실행하거나 스필 파일 전체를 출력할 필요가 없다.
병렬 자료 조회도 반환 전에 필요한 필드·문단을 선택한다. 이미 확보한 값은 `inputs`의
`$ref`로 가공하고, 판단에 필요한 부분만 모델에 반환한다.

명시 `inputs`의 이름을 인자로 묶으면 성공 프로그램이 함수 후보가 된다. 개인 값은 복사하지 않고 기존 증류 판단 후 등록하며, 새 입력 검증은 실제 호출에서 쌓는다.

### 서류를 만들고 다시 돌릴 때 — 채우기·그리기·이미 있는 파일

`[self:fill]`은 채운 뒤에도 값이 없어 남은 자리를 `remaining`(+`warning`)으로 알린다. `filled`만 보고 다 채웠다고
판정하지 않는다. DOCX는 본문·표·글상자와 머리글·바닥글의 자리를 함께 채운다. `[self:read]`의 DOCX 결과는
머리글·바닥글 글자를 `header_footer`에 따로 싣는다.
만든 서류는 `[engines:render]{path}`로 그려 본다. PDF·엑셀 장부와 워드류 문서(docx 등, PDF로 바꾼 뒤 `pdf_path` 동봉)가
쪽별 PNG로 나온다. 장부는 열이 많으면 쪽이 갈리므로 `total_pages`·`truncated`를 읽는다.

같은 폴더에서 프로그램을 다시 돌리면 낱말마다 이미 있는 대상을 다르게 다룬다.

| 낱말 | 대상이 이미 있을 때 | 프로그램이 할 일 |
| --- | --- | --- |
| `self:copy`·`self:move` | 덮어쓰지 않고 `이름 (2)`로 저장, `path`가 요청과 다르고 `renamed`·`warning` | 응답의 `path`를 쓰거나, 새로 만들 것이면 먼저 `[self:delete]` |
| `self:sheet` append | 기존 행 뒤에 더 붙는다 | 틀에서 새로 복사한 파일에 붙인다 |
| `self:sheet` calculate·range_write, `self:document` edit | `output`이 있으면 거절 | 새 경로를 주거나 먼저 지운다 |
| `self:fill`·`self:write` | 덮어쓴다(`fill`은 `replaced_existing:true`) | 바꿔도 되는 산출물에만 |

이동(`move`)을 동반한 정리는 목록·영수증을 **항목마다** 또는 이동 전에 기록한다. 마지막에 한 번 쓰면 중간 실패 뒤 이미 옮긴 파일이 목록에 없어 다음 실행이 그 파일을 잃는다(68회차: 음성 절의 실패 뒤 앨범·중복으로 옮긴 3건이 목록 밖). 막 복사된 사진 폴더는 `[self:photo]`가 파일의 EXIF 를 직접 읽어 `taken_at`·`width`·`height` 를 채우며, `[sense:listen]` 은 말 없는 파일을 `chars:0`·`no_speech:true` 로 돌려준다(둘 다 실패가 아니라 값).

## 후보·본문 미리보기와 전체 값

작은 결과는 그대로, 큰 결과는 예산 내 짧은 필드·여러 행을 표시한다. 여러 문자열이 함께
잘릴 때는 온전한 앞쪽 행을 우선한다. 나머지는 미검토이며 원천 누락과는 다르다.
`_preview.changes`는 생략 경로·전체/표시 수·`read_args`를 제공한다. `changes_omitted`가
양수면 진단도 일부이므로 최상위 read_args로 읽는다. 날짜·이름은 필요한 경로만 더 읽는다.
변수·result_ref.input_args는 전체 값을 유지한다. 조건 필터·필드 선택은 전체 값에 적용해 반환한다.

`evidence_summary`는 내부 도구·원천 실패를 상위 실행 성공과 구분한다. 오류의 `result_ref.read_args`는 진단을 먼저 연다. 가이드 재독 대신 변경 확인은 `read_guide`의 `if_hash`, 특정 절만 재확인할 때는 `section`을 쓴다. 본문이 문맥에서 사라졌으면 전문을 다시 읽는다.
문단 위치는 `self:grep`의 `pattern`·`context`로 찾는다.
액션의 인자가 불명확하면 `describe`의 `callable_contract`와 `target_description`을 함께 본다.
반환 모양도 같은 곳에서 확인한다 — 변환자마다 목록(`filter`)과 `{items,count,success}` 봉투(`dedup`)가 다르고, 봉투에 `len()`을 쓰면 행 수가 아니라 키 수다(2026-10-27 실측).
legacy-envelope 액션의 구판 전용 설명에는 소스의 `target_description_edition: 1`을 표시해 새 판본 조회에서 제외한다.
실패의 `diagnostic.details`에 사용 예시·허용 값·hint가 있으면 소스 탐색 전에 이를 확인한다.

## 과거의 긴 문장을 현재 문법으로 옮길 때

호출 이력의 원문을 보존하고 입력·반환·실패 정책을 먼저 확인한다. 자동 봉투 추출은 명시
`.items` 접근으로, `each`의 자동 펼침·부모 필드 승계는 `flat_map`과 명시 필드 복사로 바꾼다.
여러 독립 단계의 결과가 필요하면 마지막에 Record로 모아 반환한다.
`on_error:"collect"`가 만든 Result 목록은 `each` 안의 `is_ok/unwrap`으로 다룬다.
외부 도구의 실패는 catch·fallback으로 값을 반환하거나 영수증으로 재개해도
`source_complete:false` 근거로 남는다. 순수 계산 복구와 구분한다.
실제 개정 이전 원문 12개의 변환·검증 사례는
[긴 문장 재현 보고서](../../docs/experiments/legacy_long_replay_2026_09_25/report.md)를 참고한다.

## 설치된 Python 라이브러리

함수·생성자·객체 메서드는 `[self:script]{id:"python_libraries",args:{...}}`로 호출한다. 함수별 등록이 필요 없으며
객체는 같은 최상위 실행 안에서 전달하고 종료 전에 값/파일로 변환한다.
[직접 호출과 오류 복구 예제](python_libraries.md)를 따른다.


### CSV·경고·재사용 진단

`$행 >> [self:write]{path:$출력,format:"csv"}`는 특수문자를 인용한다. `columns:["이름","금액"]`은 열 선택·순서이며 빈 입력에 필수다. null/결측은 빈 셀, 중첩 값은 사전 변환한다.
집계 제외 건수는 `aggregation_skips`, 중간 도구 경고는 `.items` 투영 뒤에도 `execution_notes`로 확인한다.
`reuse.skipped`는 미복원 이유·위치·변경 지문 차원(옛 기록은 자료 부재)을 보여준다.

### JSON 원장과 검침 상태

Result 목록을 그대로 `json()`에 넣지 않는다. `is_ok`로 나누고 성공은 `unwrap`,
실패는 `error_of`에서 필요한 필드를 골라 일반 목록·레코드로 만든 뒤 저장한다.
`json()`은 알려진 Result·Unit·함수·외부 참조를 중첩 구조까지 사전 검사한다.
미확정 값은 실행 시 검사하며 `try/catch`·fallback의 값 오류 복구는 유지한다.

`[self:write]{content:json($rows)}`는 format 생략 시 맨 배열 원문을 저장한다.
`format:"json"`을 명시하면 목록도 `{items,count}` 봉투로 저장한다. `원장에누적`의
현재 함수는 전자를 쓴다. `self:ledger`의 select/append/upsert는 맨 배열에 target을
생략하고, 봉투에는 `target:"items"`를 지정한다. 실패의 root_type·target·hint로
경로를 바로잡으며 원래 파일 모양을 임의로 갈아쓰지 않는다.

`table:since`의 `seeded:true`는 첫 관측임을 뜻한다. 실행 중 반환의
`state_committed:null`·`state_commit_status:"pending"`은 저장 대기다. 전체 실행 봉투의
`state_commit.status`가 `committed`여야 기준선이 확정됐다. 잡힌 실패로
`source_complete:false`인 프로그램은 기준선을 확정하지 않는다(`not_committed`).
`failed`는 저장 중 실패이며 일부 쓰기가 남을 수 있다. committed 수는 확정한 action 묶음 수이며 실패 묶음의 부분 효과는 알 수 없다. `partial`은 일부 묶음만 확정된 상태다. 전체 롤백을 뜻하지 않는다. `peek`은 저장하지 않는다.
스트림 정리는 자동으로 하지 않으며, 기존 DB를 별도 관리할 때는 백업과 정확한 키를 확인한다.

## 재실행과 결과 파일 충돌

공유창고 HTML의 링크는 디스크상의 상대 경로와 실제 공개 URL을 구분해 검사한다.
`/f?path=자료/본문.html`에서 `href="다음.html"`은 `/다음.html`로 해석된다.
파일 존재 검사만 했으면 "파일 위치 기준 확인·HTTP 미검증"으로 보고한다. 생성할 공유판은
manifest의 실제 URL이나 `/f?path=<URL 인코딩한 창고 상대경로>`를 사용한다. 원문 그대로
서빙하는 창고에 자동 링크 변환을 기대하지 않으며, 보존 대상 원본은 임의로 수정하지 않는다.

`self:copy`는 `if_exists:"rename"`(기본)·`"fail"`·`"overwrite"`를 받는다.
`self:fill`의 기본은 `overwrite`, `self:sheet`의 `range_write/calculate` 기본은 `fail`이다.
정책은 명시할 수 있고, 생성·복사가 성공한 파일만 게시한다. 폴더 복사는 파일별 확정이며
전체 원자 트랜잭션은 아니다. `rename`이면 응답의 실제 `path`(복수 파일은 items)를 이어 쓴다.
RED 수리 스테이징·회원 원격 fill은 overwrite만 지원하며 다른 정책을 실행 전에 거절한다.
템플릿 복사 뒤 행을 추가하는 프로그램을 다시 실행할 때는 overwrite를 명시해 초기화하거나
새 출력 경로를 사용한다. 복사 결과의 이름이 바뀌었는데 요청했던 옛 경로에 append하지 않는다.

검색 배치의 일부가 실패하면 실패 응답의 `diagnostic.partial`(catch 안에서는 `$error.partial`)에 원래 `items`, `errors`, `sections`가 남는다. 성공한 행은 보관하고 `errors`의 검색어만 다시 조회한 뒤 합친다. 전체 성공으로 간주하지 말고 실패·누락의 해소를 확인한다.

## 판단 경계와 실행 묶음

독립 조회·명시 투영·계산·기계 검사·출력은 한 프로그램으로 잇고, 원문 해석이나 행동 선택이
달라지는 곳에서 값·판본·원문 참조를 반환한다. 보고서는 본문→변환→검수→전달, 표는
독립 조회→단위/판본 확인→계산, 원격 작업은 접수증→기존 완료 대기→효과 확인으로 잇는다.
짧은 모델 폴링이나 미확인 효과의 재전송을 반복하지 않는다. 빈 결과를 성공으로 바꾸지 않는다.
`resume`은 기존 영수증 회수, `reuse`는 계약상 유효한 읽기 재사용이다. 변경된 입력의 검사·승인을
승계하지 않는다. 안정된 반복 절차만 [능력 변경](capability_change.md)으로 저장하며,
단순 셸·Python·Wolfram 작업은 그대로 쓴다. 등록 수·IBL 비율은 성과가 아니다.
