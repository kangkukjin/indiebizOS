# 파일 Script 실행과 등록 — [self:script]

추가·수정·등록 해제의 반복 절차는 [능력 변경](capability_change.md)의 `능력변경완료` 관용구로 연결할 수 있다.

> 2026-08-07 신설. **결정화 사다리의 가운데 가로대** — 자율주행이 `[self:write]`+`[self:script]{path}` 로 만들어
> 검증까지 끝낸 스크립트를 "몸의 일부"로 승격시키는 관문. 이게 없던 시절엔 완성 스크립트가
> /tmp 고아가 되거나, 트리거가 자연어 위임([others:delegate])으로 매번 본격 모델을 깨워야 했다.

## 회원대화앱

서명 등록된 `/m/talk`에서 파일은 회원 폴더의 상대 경로다. 회원 기기 설치가 필요 없다.
검토한 공개본과 이 회원의 등록본만 검색한다. Python 3.13 환경에서 매번 새로 실행하며 외부 통신은 없다.
아래의 주인용 `~turn`, 실행 이력, 인터프리터·백그라운드·등록부 관리 기능은 대화창에 제공하지 않는다.

```ibl
[self:script]{op:"list",query:"압축"}
```

`inputs`의 `src`에 아래 Python을, `input`에 업로드 응답의 상대 경로를 넣는다.

```python
import csv, json, sys
from pathlib import Path
args = json.load(sys.stdin)
with open(args["path"], encoding="utf-8-sig", newline="") as f:
    count = sum(1 for row in csv.DictReader(f))
Path("out/count.txt").write_text(str(count))
print(json.dumps({"count": count}))
```

```ibl
[self:write]{path:"count.py",content:$src}
[self:script]{path:"count.py",args:{_files:[$input],path:$input}}
```

`args._files`의 파일만 복사하고 나머지 인자를 JSON stdin으로 준다. JSON 반환은 print 또는 `INDIEBIZ_SCRIPT_RESULT` 파일로 한다.
오류가 나면 진단을 확인해 회원 파일을 고치고 다시 실행한다. 산출물은 `out/` 바로 아래에 일반 파일로 저장한다.
`saved_files`는 시스템이 붙인 저장 영수증이다. 값이 객체가 아니면 `result`에 담긴다. 다운로드와 후속 입력에는
`saved_files[0].path`를 사용한다. 재사용은 `[self:script]{op:"register",path:"count.py",id:"건수"}`로
회원 폴더의 `scripts/건수.py`에 신규 복사한 뒤 `path` 대신 `id:"건수"`로 호출한다.

### 회원용 업무 라이브러리

- 이미지 처리는 Pillow(`PIL`)와 pillow_heif를 쓴다. 등록본은 `[self:script]{id:"이미지변환",args:{_files:[$input],path:$input,format:"webp",max_side:1200}}`로 크기를 조절하고 EXIF를 제거한다.
- 엑셀은 openpyxl·XlsxWriter로 XLSX를 읽거나 쓰고 xlrd로 XLS를 읽는다. 외부 데이터에서 온 문자열을 수식이나 링크로 해석하지 않도록 처리한다. 수식의 계산 결과가 필요하면 Python에서 별도로 계산해 검산한다.
- PDF 텍스트·표는 pypdf·pdfplumber로 읽고 ReportLab으로 생성한다. 한글 글꼴은 `pdfmetrics.registerFont(TTFont("KR", "/opt/NanumGothic.ttf"))`로 등록한다. 스캔 문서의 OCR은 포함하지 않는다.
- 데이터 분석은 pandas·NumPy, 그래프는 Matplotlib(Agg)를 쓴다. 한글은 `FontProperties(fname="/opt/NanumGothic.ttf")`를 축과 제목에 지정한다. Markdown과 BeautifulSoup도 있다.
- 큰 결과는 `out/`에 저장하고 다시 열어 검증한 뒤 요약만 반환한다. 계산은 30초, 384MiB, 입력·출력은 각각 16개 합계 32MiB까지다. 인터넷 접속과 패키지 추가 설치는 제공하지 않는다.

다음 예시는 `args`에 `_files`로 명시한 주문 엑셀 상대 경로를 `path`로도 받아 매출을 집계한다.

```python
import json, sys
import pandas as pd
from pathlib import Path

args = json.load(sys.stdin)
orders = pd.read_excel(args["path"], engine="openpyxl")
orders = orders.drop_duplicates("주문번호")
orders["순매출"] = (orders["수량"] * orders["단가"]).where(orders["상태"] != "환불", lambda x: -x)
sales = orders.groupby("지역", as_index=False)["순매출"].sum()
dest = Path("out/지역별.xlsx")
with pd.ExcelWriter(dest, engine="xlsxwriter", engine_kwargs={"options": {
        "strings_to_formulas": False, "strings_to_urls": False}}) as writer:
    sales.to_excel(writer, sheet_name="집계", index=False)
check = pd.read_excel(dest, engine="openpyxl")
assert check["순매출"].sum() == orders["순매출"].sum()
print(json.dumps({"total": int(check["순매출"].sum())}))
```

[운영 한도와 격리 정책](../../docs/MEMBER_TALK_SCRIPT.md)

## 설계선 — 파일 실행과 IBL 연결 (2026-10-01 개정)

등록 스크립트의 수명은 `[self:script]{id:"구성요소수명",args:{kind:"script"}}`로 조회한다.
등록 파일은 `data/scripts/` 안에 둔다. 봉인 실행 세대가 이 디렉터리를 정본에 링크해도
입력과 디렉터리의 실경로를 함께 비교한다. 디렉터리 밖을 가리키는 파일 링크는 거절한다.
신규 등록은 `created_at`을 남기고 재등록해도 유지한다. 옛 항목의 생성일은 모르면 null이며,
기존 `registered_at`도 재등록 시 보존한다. 등록 갱신은 `registration_updated_at`, 실행은
`last_run`으로 구분한다. 구현 변경·버전별 검증·수리 이력과 기록 방법은 `body.md`의
「구성요소 수명」 절을 따른다. 성공 실행만으로 기능 검증일을 갱신하지 않는다.

**실행은 파일을 기준으로 하고, IBL은 입력과 결과를 연결한다.** 코드 문자열을 실행기에
끼워 넣어 traceback을 재작성하지 않는다. Python 실행부(`backend/base/file_script.py`)는
IBL 파서·값·오류 객체에 의존하지 않는다. IBL 어댑터와 재현 CLI가 같은 실행부를 쓴다.

- 저작: `execute_ibl.inputs`의 Text를 `self:write.content`에 전달한다. 따옴표·역슬래시·탭·한글을
  IBL 코드 안에 다시 이스케이프할 필요가 없다. 삼중 따옴표는 기존 문자열 이스케이프를
  해석하므로 raw 코드 통로가 아니다. 코드 저작·수정은 inputs를 기본으로 쓴다.
- 수정: **기존 `self:edit`**의 `old_string/new_string` 또는 줄 범위를 사용한다. 수정 문자열도
  inputs로 전달한다. 전체 파일 재전송이나 셸 heredoc은 필요하지 않다.
- 실행: 등록 `id` 또는 **현재 턴의 `~turn/*.py` 경로** 중 하나를 참조한다. 임시 실행은 등록 원장을
  바꾸지 않는다. Python은 현재 몸의 인터프리터로 argv 실행하며 셸을 거치지 않는다.

모델의 `describe:["self:script"]` 응답에는 `authoring_examples`가 포함된다. 경로 실행은
stdin 객체→결과 파일, `registered-json/1` 등록 실행은 stdin 객체→stdout JSON의
최소 동작 예제가 각각 나온다. 등록 ID는 먼저 `op:list`에서 해당 계약을 확인한다.

등록 이름을 알면 `[self:script]{op:"list",id:"등록이름"}`으로 상세 계약을 확인한다.
`op:"list"`의 `query`는 정확한 이름, 공백·대소문자 차이, 세 글자 이상 접두어, 설명 어절 순으로
최대 10개를 돌려준다. 이름이 다른 후보를 자동 실행하지 않는다. 관용구까지 함께 찾으려면
주인 직접 대화에서 [통합 조회](workflow.md)에 목적을 쓴다. `script:이름`의 상세는
`describe` 대신 `[self:script]{op:"list",id:"이름"}`으로 본다.

등록 스크립트·저장 함수·관용구는 현재 형태 그대로 조합한다. 필요한 부품은 목록·검색으로
찾고, 스크립트는 `op:list`의 계약, 함수는 `describe`로 입력·결과·조건을 확인한다.
이미 필요한 계약을 받았다면 조회를 반복하지 않는다. 계약이 없다는 사실은 실행 가능·완료
보장이 아니다. 함수 계약은 현재 하위 부품까지 컴파일해 얻는다.

등록 부품을 작성·수리할 때는 기존 `callable_contract`에 필수 인자·조건별 제약·다음 부품이
읽을 반환 필드를 적는다. 효과를 확정하지 못하면 `unknown`을 유지한다. `보고서HTML`은
src·dst와 선택 인자, 결과 items의 path·bytes·table_structure를 이 계약으로 검사한다.
HTML 생성·표 구조 보존은 시각 검수나 공개 승인과 다르며 `publication_pending`을 확인한다.
행 목록을 반환하는 부품은 `result: {items: 'List<Record>'}`처럼 연결할 필드를 선언한다.
`result: Record`만으로는 `items`의 존재를 보장하지 않는다. op마다 필수 인자·추가 반환 필드가
다르면 `variants`로 선언한다. `수집관용구`는 모든 op의 items·count와 prepare의 plan,
select의 selection, match의 match_info를 선언하므로 `본문에서찾기`의 결과를
`.items` 추출 없이 `table:select`·`table:each` 등 행 연산에 바로 연결할 수 있다.

### 실행 성공과 작업 판정

종료 코드 0·IBL `success:true`는 실제 작업의 합격과 다를 수 있다. 검증 스크립트는 명시
`operation_outcome:{status:"passed"|"failed",message:"판정 근거"}`를 실행 봉투에 선언한다.
`registered-json/1`은 stdout 최상위, `ibl-script/2`는 `protocol`·`ok`·`value`와 같은 층이다.
typed `value` 내부의 동명 필드는 업무 데이터이며 판정으로 해석하지 않는다. 선언 판정은
동기·백그라운드·회원 실행에서 값과 별도로 전달되고 원 작업 ID로 중복 집계를 피한다.
작업 판정이 failed여도 정상적으로 반환한 검증 결과는 계속 조합할 수 있다.
pending·unknown은 passed/failed로 추정하지 않으며 해당 부품의 상태 계약으로 처리한다.

## 미등록 Python 파일을 조합하기

다음 프로그램의 `inputs`에 `본문`(Python Text)과 `자료`(Record)를 넣는다.

```ibl
#!ibl edition=2
$f=[self:write]{path:"~turn/분석.py",content:$본문}
$r=[self:script]{path:$f.path,args:$자료}
return $r.items >> [table:filter]{where:($행)=>$행.n>2}
```

Python 본문 예시:

```python
import json, os, sys
from pathlib import Path
args = json.load(sys.stdin)
print("분석 중")  # stdout과 stderr는 모두 진단용
result = {"items": args["items"]}
path = Path(os.environ["INDIEBIZ_SCRIPT_RESULT"])
tmp = path.with_suffix(".tmp")
tmp.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
tmp.replace(path)
```

`args`는 JSON 객체 하나다. 결과 파일에는 JSON 값 하나를 쓴다. `null`도 값이다.
`args`는 JSON 객체이며 Python은 `json.load(sys.stdin)`으로 읽는다. 위치 인자 목록·`sys.argv[1]` 계약이 아니다. 파일 저장만 하는 프로그램도 아래처럼 반환 JSON을 써야 한다.

```python
from pathlib import Path
import json, os
Path(os.environ["INDIEBIZ_SCRIPT_RESULT"]).write_text(
    json.dumps({"saved": True}), encoding="utf-8")
```

**종료 코드 0 + 결과 파일 없음은 `RESULT_MISSING`**, 잘못된 JSON은 `RESULT_INVALID`다.
stdout으로 되돌아가 값을 찾지 않는다. 종료 코드 비0·시간 초과는 실패이며 결과를 이미 썼다면
부분 값으로 보존한다. 오류 원문은 stderr 파일, 표시되는 꼬리는 비밀값 마스킹을 거친다.

권한은 이미 임의 로컬 코드 실행을 허용받은 **제한 없는 주인 실행 문맥**이다. 회원·이웃·포털·
노드가 제한된 에이전트는 거절한다. 리허설 출처 표시는 기존 Script의 자식 환경을 승계한다.
폴더 제한은 코드의 소속을 정할 뿐 **Python의 파일·네트워크 접근을 가두지 않는다**.
로컬 동기 실행만 지원하며 `timeout` 기본 300초, 최대 3600초다. `id`, `args_file`,
`interpreter`, `target`, `callable_contract`, `background:true`를 함께 주지 않는다.
코드 묶음은 작업 폴더의 Python 파일들(총 8MiB 이하), 결과는 32MiB 이하이며 코드 링크는 거절한다.
비-Python 자료는 원래 작업 디렉터리에서 읽는다. 외부 자료·환경까지 동결하는 재현은 아니다.

### 실패 → 부분 수정 → 새 시도

```ibl
#!ibl edition=2
[self:edit]{path:"~turn/분석.py",old_string:$수정전,new_string:$수정후}
$r=[self:script]{path:"~turn/분석.py",args:$확정입력}
return $r.items
```

`수정전/수정후`는 inputs Text다. 앞 실행의 확정 값은 반환된
`result_ref.completed_calls`의 `input_args` 또는 기존 `$ref`로 `확정입력`에 연결한다.
단일 프로그램 후반 실패의 순수 계산값도 `result_ref.failed_calls[].input_args`로 회수할 수 있다.
회수한 `$입력`은 도구 인자 Record이므로 `args:$입력.args`로 연결한다. 생략된 완료 호출 목록은
`result_ref.calls_read_args`로 읽는다. 비밀값 마스킹·원천 불완전성과 기존 참조 권한은 유지된다.
읽기 재사용은 기존 `reuse:{run_id}` 규칙을 따른다. Script 효과는 **unknown**이며 자동 결과
재사용·자동 재시도 대상이 아니다. 실패에도 외부 효과가 남았을 수 있으므로 수정 후 실행은
**새 시도**다. 같은 코드·입력의 `resume`은 확인된 성공/실패 영수증만 복원한다. 코드/환경 변경은
`RESUME_DIVERGED`로 거절하며 `details.changed`에 `invocation_dependency.source_hashes`(코드),
`environment_metadata_fingerprint`(환경), `interpreter` 등의 변경 지문을 표시한다. 미완료 영수증은 `EFFECT_UNCERTAIN`으로 막고 Python을 다시 돌리지 않는다.

실제 작업 문맥의 `~turn`은 그 작업의 도구 호출 사이에 유지된다. 작업 ID가 없는 독립 API 호출은
요청마다 다른 폴더를 받으며 같은 요청의 resume은 원래 폴더를 쓴다. 코드 사본·stdin 원문·
stdout/stderr·결과·실행 메타는 `data/script_runs/transient/`의 비공개 실행 폴더에 남는다.
파일 지문과 실행 증거 경로는 IBL 증거에 연결된다. **7일 보존 후 정기 정리**하며 작업 파일도
마지막 실행/작성 후 7일 지나면 정리한다. 실행 중 잠금이 있으면 건드리지 않는다.

몸의 프로그램을 고치는 턴에서도 `~turn` 파일은 평소와 같다. 임시 파일은 확정(apply)·커밋 대상이
아니다. 구현 파일로 복사하거나 이동하면 그 대상 경로의 쓰기 관문과 확정 절차를 따른다. 다른 턴의
파일과 실행 기록 폴더를 임시 작업 경로로 쓸 수 없으며 심볼릭 링크·하드 링크도 허용하지 않는다.

실행 기록은 증거 경로와 기존 원문 조회로 확인한다. 파일 도구는 보호된 실행 기록
폴더를 직접 열거나 수정하지 않는다. 명시 재현은 저장소에서 다음처럼 실행한다.

```bash
.venv/bin/python backend/file_script_cli.py <실행 증거의 record 경로>
```

CLI는 코드·stdin 지문, 보존 기간을 확인한 뒤 동일 인터프리터·cwd·결과 통로로 **새 시도**를 만든다.
보존 코드 폴더의 파일 집합도 대조하므로 나중에 추가된 모듈·바이트코드·링크는 거절한다.
실제로 복사할 코드와 stdin 바이트를 다시 대조하며, 보존 기록을 고쳐 새 코드를 시험하지 않는다.
코드 수정은 원래 `~turn` 작업 파일에 적용하고 새 시도로 실행한다.
진행 중·중단되어 효과가 불명인 기록은 재현하지 않는다. 만료/삭제된 원문을 마스킹본으로 대체하지
않는다. 결과 JSON만 수리해 조사할 때는 저장된 파일을 읽으며 계산을 자동 재실행하지 않는다.
정기 승격 검토는 보존 중의 코드·입력·오류 증거를 이용할 수 있고, 검증된 코드를 나중에 등록하는
것은 허용한다. 승격 자체를 자동 실행하지 않는다.

## 몸의 되풀이 명령은 등록돼 있다 (2026-09-05)
관문 배터리·시험 실행처럼 매 수리 주행이 같은 명령을 치는 일은 이미 등록 스크립트다 — 셸로 다시 치지 말고 `[self:script]{op: "list"}` 로 id 를 보고 `run` 한다. 고치기 뒤 검증이 같은 프로그램에 든다: `$r=[self:script]{id:"<시험 스크립트>",args:{files:["<시험 파일>"]}}; $r.items >> [table:select]{columns:["file","passed","failed","failures"]}`. 결과 객체의 items 목록을 명시적으로 선택한 뒤 표 연산에 전달한다.

**검증의 범위는 바뀐 곳이다.** 수리·개발 주행의 시험은 고친 모듈의 시험 파일만 준다 — 전수(수천 건·수 분)는 커밋 관문과 CI 의 몫이고, 시험 스크립트는 전수를 전경으로 받지 않는다. 오래 걸리는 스크립트는 전경으로 붙들지 말고 핸들로 받는다: `[self:script]{op: "run", id: "<id>", background: true}` ⏎ `[self:script]{op: "status", job_id: "<받은 job_id>", wait: 240}` — 끝날 때까지 한 호출로 기다리고(진행 줄이 함께 온다), 프로세스 목록·로그 파일을 뒤지는 폴링은 하지 않는다.

## op 5종

```
[self:script]{}                                                          ← list: 목록+마지막 실행 상태
[self:script]{op: "register", path: "data/scripts/정산.py", description: "월간 정산"}
[self:script]{op: "run", id: "정산", args: {"month": "2026-08"}}
[self:script]{op: "remove", id: "정산"}                                  ← 파일은 보존
```

- **register**: 실존 파일만, **`data/scripts/` 안에 있어야 한다**(밖이면 거절+안내).
  id 생략 시 파일명. **interpreter 는 생략하는 게 정답**(아래 "어디서나 도는 원장").
  같은 id 재등록 = 갱신(수리 후 재등록이 유지보수 루프). timeout 기본 300초 —
  **재등록 시 생략하면 기존 값을 승계**한다(안 그러면 2400초짜리가 조용히 300으로 깎인다).
- register/remove의 `expected_revision`은 list가 반환한 판본이다. 빈 문자열은 새 등록 조건이다. register의 `expected_source_hash`는 준비한 본문의 SHA-256이다. 등록 쓰기는 직렬화하며 호출자를 깨뜨리는 계약 변경·해제는 거절한다. remove는 실행 상태·로그·본문을 보존한다.
- **run**: 등록 `id` 또는 위의 임시 `path` 중 하나. 아래 stdin 두 통로는 **등록 id 실행**의 계약이다. cwd = 스크립트의 폴더.
  stdin payload 는 두 통로 중 **하나**다 — 작은 리터럴은 `args`,
  큰 payload(원장 배치 등)는 **`args_file`(그 JSON 객체가 담긴 파일 경로)**.
  둘을 함께 주면 거절한다(stdin 은 하나다).

등록과 첫 실행은 같은 프로그램에서 조합할 수 있다. 검사 때 아직 없는 ID와 동적으로
선택하는 ID는 실행 직전에 실제 등록·본문·환경 지문과 계약을 확인하고 영수증에 보존한다.
이미 등록된 고정 ID는 검사 때의 정의를 계속 고정하므로, 그 정의를 갱신한 뒤 실행하려면
새 프로그램으로 검사한다. 관리 작업(list/register/remove/status)은 현재 원장을 관측한다.
실행 시점 지문이 다르면 예전 실행 결과를 재사용하지 않는다.

### 상태가 변하는 도구를 반복 조작할 때

행동 응답의 관측·상태·판본을 다음 판단에 재사용하고, 같은 응답의 다른 부분을 읽으려고
도구를 재호출하지 않는다. 외부 변화 가능성이 있으면 새로 관측하거나 판본 조건을 붙인다.
읽기 전용 조회와 실제 상태·시간을 바꾸는 명령을 구분한다. 보조 스크립트의 행동 묶음은
매 행동 뒤 최신 결과로 중단 조건을 검사하고, 중단 이유·미실행 나머지를 반환한다.
실패 재시도는 대상 상태가 달라졌거나 명시한 복구 단계일 때 한다. 종료 시 마지막 유효
관측을 종료 화면과 별도로 보존한다. 이런 업무별 조건은 해당 스크립트/드라이버가 소유한다.

### 왜 `data/scripts/` 인가 (2026-08-16 개정)

등록 스크립트는 **어휘처럼 다룬다** — 결정화 사다리에서 IBL 어휘 바로 아래 가로대이기 때문이다.

| | 파일 | 추적 |
|---|---|---|
| 본문 | `data/scripts/<파일>` | ✅ |
| 정의(파일·인터프리터·설명·타임아웃) | `data/scripts/registry.yaml` | ✅ |
| 실행 상태(last_run·last_error) | `data/scripts.json` | ✗ (무시) |
| 실행 로그 | `data/script_runs/<id>-<실행 UUID>.log` (실행별 보존) | ✗ |

본문·정의는 버전 관리하고 실행 상태·로그는 분리한다. 본문 경로는 저장소 상대 경로이며,
인터프리터는 `python`·`bash`·`node` 같은 역할 이름으로 저장한다(아래 이식성 절 참고).

## 등록 id의 값 반환 계약

현재 IBL에서는 기존 스크립트도 직접 호출한다. 기존 스크립트의 JSON stdin 형식은 그대로다.
JSON stdout은 객체·목록·스칼라 전체가 값이고, 평문 stdout은 완전한 문자열이다.
등록 계약이 `ibl-script/2`이면 실행기가 응답의 `value`를 꺼내 IBL 변수에 넣는다. 예를 들어 `value`가 `{"text":"본문"}`이면 `$r.text`로 읽는다. `.items` 자동 추출은 없다.

```ibl
#!ibl edition=2
$r=[self:script]{id:"수집",args:{}}
$r.items >> [table:sort]{by:"mb",descending:true} >> [table:take]{n:5}
```

위 `수집`은 등록 id 예시다. 실제 id는 list로 확인한다. 종료 코드가 0이어도 JSON의
`success:false` 또는 `error`는 실행 실패다. 부분 원천 표지도 경계에서 전파한다.
검증·빌드처럼 실행 자체는 성공했으나 내부 작업 판정이 실패일 수 있는 스크립트는
stdout 최상위에 `operation_outcome: {status:"passed"|"failed", message:"판정 근거"}`를
명시한다(message는 선택). 기존 `ok`·`items`와 반환값은 그대로 읽을 수 있고 제어 흐름을
실패로 바꾸지 않는다. 실행기가 부여한 실행 ID와 판정은 IBL 증거 및 감독의
`operation_failures`에 전달된다. 같은 실행의 상태 재조회·영수증 재사용은 한 감독 턴에서
한 번만 실패로 집계한다. 새 실행은 별개다. 임의의 `ok:false`, 중첩 데이터나 행의
`exit_code`는 작업 실패로 추측하지 않는다. 선언 없는 과거 실행의 미관측을 성공으로
해석하지 않으며, `operation_failures`는 개별 assertion 수가 아닌 실패한 작업 수다.
`operations_observed`는 명시 판정을 관측한 작업 수이며 선언 없는 실행은 포함하지 않는다.
백그라운드 작업의 프로세스 상태는 `done`이어도 내부 판정이 실패이면 완료 알림에 실패를
표시한다. 명시 타입 프로토콜의 `value.operation_outcome`은 일반 데이터로 남는다.
새 명시 타입 프로토콜(`callable_contract`의 `ibl-script/2`)은 opt-in이며 기존 스크립트의
본문·등록을 이 프로토콜로 바꾸지 않아도 현재 IBL에서 호출할 수 있다.
list/register/remove/status는 관리 결과 Record를 반환한다. 기존 등록의 background 실행은
job_id 영수증을 반환한다. 등록 JSON·명시 값 스크립트 모두 로컬 background를 지원하고 결과 값을 접수증에서 회수한다.
list의 등록 목록과 status의 작업 목록은 `.items`로 꺼내 table에 전달한다.
status의 `.items`는 완료 뒤에도 작업 행이며 스크립트 업무 값은 `.result` 또는 `.items[0].result`다.
목록·상태는 수정 실행에서도 새로 관측한다.

```python
import sys, json
args = json.loads(sys.stdin.read() or "{}")
print(json.dumps({"items": [{"value": args.get("value")}]}))
```

## 큰 payload — 나르지 말고 가리킨다 (`args_file`, 2026-09-01)

수십 행짜리 원장 갱신을 `args` 리터럴로 쓰면 IBL 문장 안에 킬로바이트가 박힌다.
그 마찰이 이틀 연속 셸 stdin 우회를 낳았고(등록 통로 밖 실행 = 실행 이력·상태가
굶는다), 그래서 **payload 를 파일로 두고 경로만 넘기는 통로**가 생겼다.
계약은 `args` 와 같다 — **JSON 객체 하나**(배열·스칼라는 거절). 상대경로는 저장소 루트 기준.

```
[self:write]{path: "<payload 경로>", content: "<{op, path, items…} JSON>"}
[self:script]{op: "run", id: "<등록 id>", args_file: "<payload 경로>"}
```

결과에 `args_file`·`args_bytes` 가 실린다 — 가리키는 값은 호출 밖에서 바뀌므로
**무엇으로 돌았는지**를 결과만 보고 알 수 있어야 한다.

## 결과를 다음 스크립트에 전달하기

`$r=[self:script]{id:"수집",args:{}}; [self:script]{id:"검증",args:{op:"accept",data:$r}}`처럼
값을 명시적으로 넣는다. 파이프를 쓰면 전체 args 객체가 전달된다:
`{op:"accept",data:$r} >> [self:script]{id:"검증"}`.
IBL의 부분 실패는 실행 증거로 보존한다. 일반 데이터에 근거 없는 success 표지를 새로 붙이지 않는다.
기존 저장 프로그램의 input_as·자동 봉투 추출은 docs/compatibility/ibl_legacy_script.md에 기록돼 있다.

## 어디서나 도는 원장 — 인터프리터는 역할 이름만

registry.yaml 은 **git 추적 대상**이라 3 OS 로 그대로 클론된다. 여기에 인터프리터 *경로*를
적으면 원리적으로 부서진다 — 맥의 `.venv/bin/python3` 은 윈도우에선 `.venv\Scripts\python.exe`,
`python3.13` 은 다음 업그레이드에 없고, `/opt/homebrew/...` 는 이 기기에만 있다.

**인터프리터는 '몸의 명사'다** — "지금 무슨 파이썬으로 도는가"는 그 몸의 런타임만 아는 사실이지
원장에 적어 다른 몸에 부칠 데이터가 아니다("명사의 자리" 헌법). 그래서:

| 층 | 값 |
|---|---|
| 원장(registry.yaml) | **역할 이름**만 — `python` · `bash` · `node` |
| 런타임(`_resolve_interpreter`) | 파이썬=`sys.executable`(그 몸 자신) · 그 외=PATH 조회 |

- register 에서 interpreter 를 **생략하면** 확장자로 역할이 정해진다. 이게 기본 사용법이다.
- 경로를 명시하면 존중하되 **경고**를 함께 낸다. 그리고 `scripts/check_win_portability.py`
  (pre-commit + CI portability.yml)가 커밋을 거절한다 — 추적 원장에 경로가 들어가는 길을 막는다.
- **자가치유**: 다른 기기·옛 형식에서 온 원장에 경로가 박혀 있고 이 몸에 그 경로가 없으면,
  런타임이 파일명에서 역할을 되살려 실행하고 `interpreter_note` 로 그 사실을 알린다
  (윈도우식 `C:\Python\python.exe` 도 두 구분자 모두로 잘라 해소한다). 마이그레이션 없이 돈다.
- 특정 파이썬이 꼭 필요하면 인터프리터를 박지 말고 **스크립트 본문이 스스로 처리**하게 한다.

프로세스 생존·분리 실행을 구현할 때는 `common.platform_utils.pid_alive`·`spawn_detached`를 사용한다.
OS별 차이와 과거 수리는 [관측 기록](../../docs/GUIDE_OBSERVATIONS_2026_10_30.md#스크립트-프로세스-생존-확인-수리)을 참고한다.

## 스케줄에 거는 법 (라이브 실증됨)

스케줄러 태스크 `action: "run_pipeline"` + `action_params.pipeline` 에 IBL 한 줄:
```
POST /scheduler/tasks {"name": "월간 정산", "time": "09:00", "repeat": "monthly", "day": 1,
  "action": "run_pipeline", "action_params": {"pipeline": "[self:script]{op: \"run\", id: \"정산\"}"}}
```
앱 버튼(`app:` 블록 action 템플릿)·조종실 번역·워크플로우 step 도 같은 한 줄을 쓴다 — 전부 0토큰 결정론.

## 실패와 유지보수 (신고는 어휘층, 수리는 도구층)

run 실패 시 `success:false + exit_code + stderr_tail + log 경로`를 정직하게 반환하고 원장
last_error 에 기록한다(목록에서 🔴 표시). 고치는 절차: 로그 확인 → `[self:edit]` 로 파일 수정 →
`[self:script]` 로 다시 실행해 확인(셸·run_command 가 없어도 된다) → 같은 id 그대로 (파일이 같으면 재등록도 불필요). 등록 파일이
사라지면 run 이 명시적으로 알린다.

## 함정

1. ~~환경 드리프트~~ (2026-08-22 해소 — 아래 "어디서나 도는 원장" 참조). interpreter 를
   손으로 박으면 여전히 그 몸 전용 원장이 되고, CI 가 거절한다.
2. **어휘 신설 압력의 배출구**: "X 자동화 어휘 만들까?"의 기본 답은 이제 "스크립트 짜서 등록"
   이다. 새 액션은 [ibl.md] §4 기준(기존 어휘로 비싸거나 불가능 + 모양 안정)을 넘을 때만.
3. 긴 작업은 timeout 을 넉넉히 — 초과 시 프로세스가 중단된다(부분 실행 상태 주의).


## 등록 id의 긴 작업 — background + status (2026-08-21)
타임아웃(기본 300초)을 넘길 스크립트(나레이션 생성·렌더·대량 수집)는 **동기로 부르지 말 것**. 동기 호출이 타임아웃으로 죽으면 결과도 잃고, 그 뒤 셸 `sleep`/`ps` 폴링 한 번이 모델 왕복 한 번이다.
```
[self:script]{op: "run", id: "나레이션생성", args: {lecture_id: "x"}, background: true}   # → job_id 즉시
[self:script]{op: "status", job_id: "나레이션생성-20260821_233000", wait: 120}          # 끝날 때까지 ≤120초 유한 대기, done 이면 result
[self:script]{op: "status", id: "나레이션생성"}                                           # 그 스크립트의 최근 작업들
```
- 러너는 별도 프로세스(`_bg_runner.py`)라 백엔드 리로드·워커 교체에 살아남는다. `running` 인데 러너 pid 가 죽었으면 `lost` 로 정직 표시.
- 상태 파일 `data/script_runs/jobs/<job_id>.json`, 로그 `data/script_runs/<job_id>.log`.
- **진행 가시성**: 러너가 스크립트의 **stderr 를 로그에 실시간**으로 흘리고, `status`의 모든 작업
  행에 `progress`(마지막 줄들, 관측한 줄이 없으면 빈 목록)를 싣는다. 완료 뒤에도 보존하며
  stdout 결과는 진행 줄에 섞지 않는다. 긴 스크립트는 진행을 stderr 에 쓰면 된다(stdout 은 통화 자리).
  실사고: 55분짜리 나레이션 생성이 26라운드 내내 'running' 만 돌려줬다 — 로그가 끝난 뒤에야 생겼기 때문.
- wait 상한 240초(초과 요청은 신고 후 상한). 더 긴 작업은 status 를 다시 부르거나 트리거에 맡긴다.
- **접수증(2026-10-05 ③)**: background 반환에 `task_ref: {kind: "script", task_id}` 가 실린다 — 다른 긴 작업(위임·신문·렌더)과 같은 통화라
  `$r = [self:task]{op: "wait", ref: $job.task_ref, timeout: 120}` 로 기다리고 `$r.result` 를 잇는다(`[self:script]{op:"status", job_id}` 도 그대로). 상세 ibl.md '작업 접수증과 대기'.
- **취소(2026-10-07)**: `[self:task]{op: "cancel", ref: $job.task_ref}` — 러너가 스크립트와 그 자손 프로세스를 끝내고 `cancelled` 를 기록한다(보통 1~2초,
  아직이면 `cancel_requested`). 이미 끝난 작업이면 그 결과가 값으로 온다. 취소된 작업의 `status` 는 실패로 답한다(결과 없음).


## 입출력 타입을 선언하는 스크립트 계약 (선택)

Python·Bash·Node 인터프리터는 그대로 지원한다. 기존 등록의 stdin/stdout는 변경하지 않는다.
기존 등록은 계약을 새로 붙이지 않아도 현재 IBL에서 직접 호출한다.
입출력 타입까지 검사할 스크립트는 등록 시 아래 `callable_contract`와 전용 입출력 봉투를 함께 구현한다.

```yaml
callable_contract:
  version: 1
  params: {x: Number}
  result: {n: Number}
  effects: [pure]
  adapter: {protocol: ibl-script/2}
```

stdin은 `{protocol:"ibl-script/2", args:{x:3}, context:{edition:2}}`다.
stdout은 `{protocol:"ibl-script/2", ok:true, value:{n:6}}` 또는
`{protocol:"ibl-script/2", ok:false, error:"사유"}`다. `value.error`는 평범한 업무 데이터다.
입력 이름·반환 타입·JSON·종료 코드를 검사한다. 일반 args 문자열의 몸 경로 별칭은 확장하지 않는다.
새 계약과 기존 호출의 판본이 다르면 실행 전에 거절한다. 현재 새 프로토콜은 로컬·회원 PC·인증된 원격 기기의 동기 실행을 지원한다.
원격은 capabilities의 ibl-script-call/1, 회원 PC는 도우미의 ibl-script/2를 확인한 뒤 실행한다.
등록 Script의 로컬 background는 입력 계약과 결과 값을 보존한다. 회원 background·회원 args_file·직접 연결 불가 기기의 푸시 큐 전송은 지원하지 않는다.
원격 응답이 끊기면 결과 불명으로 남기며 같은 실행을 자동 재전송하지 않는다. 등록 계약을 모르는 script는 순수 캐시 대상으로 간주하지 않는다.
자세한 언어 계약은 [주 IBL 교재](ibl_composition.md)를 읽는다.


## 기존 JSON Script의 계약과 발견

기존 stdin/stdout 형식은 `adapter: {protocol: registered-json/1}`로 유지하면서
같은 `params`·`required`·`result`·`effects` 계약을 붙인다. `시험`이 이 경로를 사용한다.
`[self:script]{op:"list",query:"검증"}` 또는 `id`로 후보를 좁혀 `callable_contract`와
`execution`을 읽는다. 명시 값 봉투의 업무 필드는 실행 성공/실패로 재해석하지 않는다.
query는 이름·설명을 검색하며 두 글자 검색어도 반환한다. 정확한 이름은 길이와 무관하게
우선한다. 검색 결과가 없다는 안내는 빈 등록 원장과 구별되므로, 조건을 바꾸거나 전체 목록을 확인한다.
JSON 계약은 기존 `success:false`/`error`와 `operation_outcome` 의미를 유지한다.
등록 입력의 별칭·기본값·조건부 제약은 공통 계약 해소기로 확인한다.

검사와 실행은 같은 등록 계약을 해소한다. background 시작은 작업 접수증이고,
선언한 반환 값은 완료 뒤 `self:task`의 `result`에 있다. Python 코드·지역 import·환경
지문은 실행 의존성에 포함된다. 외부 자원에 의존하는 Script는 보수적으로 새 실행의
읽기 재사용을 막는다. `pure`는 작성자가 보증하는 명시 계약이며 자동 추론하지 않는다.
계약에 `read_resources`·`write_resources`를 적으면 병렬 가지 판정에 쓰인다(인자는 `args` 안의 이름). 효과만 적고
자원을 적지 않은 쓰기 Script는 다른 쓰기와 병렬로 돌지 못한다. 파일 자원은 절대 경로를 받을 때만 정해진다
(Script는 제 폴더에서 돈다). 문법은 [자원 선언](ibl_v2_adapter.md)을 읽는다.

## 실행 안에서 객체를 이어 쓰는 등록 스크립트

`python_libraries`는 설치 라이브러리의 함수·생성자·메서드·속성을 이름으로 호출하는 등록 ID다.
`[self:script]{id:"python_libraries",args:{op:"call",target:"statistics:mean",args:[[2,4,6]]}}`
처럼 사용한다. 객체를 이용한 조합과 export는 [호출 가이드](python_libraries.md)를 따른다.
새 어휘나 함수별 등록은 필요 없다. 목록의 callable_contract로 등록 입력 계약을 확인한다.

등록의 `callable_contract.adapter.protocol: ibl-script-session/1`은 같은 최상위 IBL 실행에서
동일 ID의 자식 프로세스를 유지하는 선택적 계약이다. args는 IBL 값 wire로 전달하며 참조 수명은
해당 실행으로 제한한다. 효과는 unknown, adapter.stateful/local_code는 true여야 한다.
Python 역할 인터프리터와 data/scripts 안의 실존 진입 파일을 요구한다. 현재는 제한 없는 주인의
로컬 동기 실행만 허용하며 background·args_file·원격 전달을 거절한다. 일반 등록 Script의
기존 JSON/ibl-script/2 계약과 영수증 재생은 바꾸지 않는다. 세션 상태의 영수증 재생은 거절한다.

세션 stdin 첫 줄은 protocol/owner/generation 초기화이며 준비 응답에는 protocol/ready/environment가
필요하다. 이후 각 줄은 invocation id와 pack된 params, 응답은 ok와 pack된 value 또는 error/partial이다.
실행 종료에 프로세스를 정리한다. 이 계약을 구현하지 않은 일반 스크립트에 세션 선언만 붙이면 안 된다.

[wolfram · Mathematica 로컬 계산과 파일 회수](wolfram.md)
