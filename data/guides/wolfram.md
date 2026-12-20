# Wolfram Language로 가설의 성립 조건과 반례 구하기

“어느 쪽이 유리한가”에서 가정에 따라 답이 바뀌거나 “항상 그런가”에서 가능한 경우를 다
따져야 하면 Wolfram Language를 고려한다. 매스매티카(Mathematica)라는 말이 질문에 없어도 된다.
자료 정제·반복 집계는 Python, 도구 사이의 전달·분기는 IBL과 조합할 수 있다. 단순 산술이나
사실 조회, 측정 자체가 빠진 문제에는 커널을 띄울 필요가 없다.

## 질문을 식으로 옮기기

- 매출이 얼마부터 흑자인가? 수량의 정수 여부와 가격·비용 단위를 정하고 `Reduce`로
  부등식을 푼다. 등호가 포함되는지, 분모가 0이거나 음수가 되는 경우도 확인한다.
- 예산이 늘면 특정 사업은 반드시 유지되는가? 선정 규칙과 동점 처리를 명시하고
  `FindInstance`로 주장을 깨는 배정을 찾는다. 원래 규칙으로 그 배정을 다시 계산한다.
- 어느 조건에서 선택이 바뀌는가? `Solve`로 교점, `Reduce`로 우세 구간, `Minimize`로
  제약하의 최솟값을 구한다. 미분·적분은 `D`·`Integrate`, 미분방정식은 `DSolve`·`NDSolve`를 쓴다.
  수치 탐색 결과만으로 전역 최적이나 반례 부재를 단정하지 않는다.

실측값·가정·미지수를 구분한다. 정확한 분수는 정수의 비로 쓰고, 근삿값은 표시할 때
`N`으로 만든다. 근을 원식에 대입하고 경계 양쪽과 예외를 검사한다. 미평가 식·경고·조건부
해를 확인한다. 식이 맞아도 모형의 전제나 실제 효과가 입증되는 것은 아니다.

## 로컬 셸에서 바로 실행

활성화된 로컬 Wolfram Engine 또는 Mathematica와 WolframScript가 필요하다. 셸 권한이 있는
PC에서 짧은 식은 직접 실행하고, 수정·검산할 분석은 UTF-8 `.wl`로 작성한다. 다음은 POSIX 셸 예다.

```sh
command -v wolframscript
wolframscript -local -code 'Reduce[12 + 2 x < 5 x && x >= 0, x, Integers]'
```

월 고정비 12, 건당 비용 2, 가격 5라면 4건에서 손익이 같고 5건부터 흑자다. 자료를 바꿔
반복하려면 아래를 `model.wl`로 저장한다. 외부 자료는 코드와 분리해 JSON으로만 읽는다.
`ToExpression`으로 입력을 실행하지 않는다. 검토한 로컬 코드만 실행하며 파일·망 접근은 격리되지 않는다.

```wolfram
data = Import[Last[$ScriptCommandLine], "RawJSON"];
{fixed, cost, price} = Lookup[data, {"fixed", "cost", "price"}];
If[!AllTrue[{fixed, cost, price}, IntegerQ] || fixed < 0 || price <= cost,
  Print["{\"error\":\"expected nonnegative fixed cost and positive margin\"}"]; Exit[2]];
profit[n_] := price n - (fixed + cost n);
region = Reduce[profit[x] > 0 && x >= 0, x, Integers];
first = Floor[fixed/(price - cost)] + 1;
ok = TrueQ[(region /. x -> first) && profit[first] > 0 && profit[first - 1] <= 0];
result = <|"exact" -> ToString[region, InputForm], "verified" -> ok,
  "items" -> Table[<|"n" -> i, "profit" -> profit[i]|>, {i, first - 1, first}]|>;
dest = Environment["INDIEBIZ_SCRIPT_RESULT"];
If[StringQ[dest], Export[dest, result, "RawJSON"], Print[ExportString[result, "RawJSON"]]];
If[!ok, Exit[1]];
```

```sh
printf '%s\n' '{"fixed":12,"cost":2,"price":5}' > input.json
wolframscript -local -file model.wl input.json
```

`verified`는 이 예제에서 직접 작성한 두 지점 검사의 결과다. 다른 프로그램도 검증의 범위를
명시한다. 그림·대형 표는 `Export`로 승인된 경로에 쓰고 경로와 크기를 결과에 담는다.
파일이 실제로 열리는지도 확인한다. 실패 시 메시지와 반환값을 함께 본다. 종료 코드가 0이어도
계산이 미평가 상태이거나 출력에 진단이 섞일 수 있다.

## 같은 파일을 IBL에 연결하기

독립 실행에는 IBL이 필요 없다. 다른 결과와 연결하려면 위 파일을 그대로 사용한다.
`args`는 마지막 인자의 JSON 파일로 전달된다. 입력 파일의 경로는 실행 중에만 유효하다.

- 일회성 작업은 제한 없는 로컬 주인의 현재 턴에서 실행한다. `inputs`의 `본문`에 위 코드를
  넣는다. 결과는 환경 변수 `INDIEBIZ_SCRIPT_RESULT`의 JSON 파일이며 stdout과 stderr는 진단이다.

```ibl
[self:write]{path:"~turn/model.wl",content:$본문}
$r=[self:script]{path:"~turn/model.wl",args:{fixed:12,cost:2,price:5}}
return $r.items >> [table:filter]{where:($row)=>$row.profit>0}
```

- 반복 사용이 검증되면 같은 파일을 `data/scripts/model.wl`에 두고 한 번 등록한다.
  `해시`는 확인한 파일의 SHA-256이다. 기존 등록을 갱신할 때는 목록의 revision을 사용한다.
  등록 실행은 stdout에 JSON 값 하나를 출력한다. 불필요한 Print나 경고가 섞이면 실패한다.
  전경·배경 모두 로컬 `wolframscript -local -file`로 실행하며 클라우드로 전환하지 않는다.

```ibl
[self:script]{op:"register",id:"흑자경계",path:"data/scripts/model.wl",expected_revision:"",expected_source_hash:$해시,description:"고정비와 건당 원가·가격이 정수일 때 첫 흑자 수량과 직전 손익"}
```

```ibl
[self:script]{id:"흑자경계",args:{fixed:12,cost:2,price:5}}
```

오류가 나면 셸에서는 원본을 부분 수정한다. 턴 작업은 `self:edit`로 수정하고
[파일 실행·재현](script.md)의 실행 기록에서 입력과 stdout·stderr를 함께 대조한다.
재현 CLI는 보존 코드로 새 시도를 만든다. 외부 파일과 커널 환경은 바뀔 수 있다.
등록 실행은 반환된 log를 확인한다. 시간 초과나 중단 뒤에는 이미 발생한 효과부터 확인한다.
