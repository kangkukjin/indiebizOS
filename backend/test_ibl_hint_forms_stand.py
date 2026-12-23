"""거절문·경고문이 "이렇게 쓰라"고 댄 꼴은 실제로 선다(2026-12-23).

안내 문장은 식 모듈 여섯과 실행 전 검사 셋에 흩어져 있고, 저마다 알리는 값(이름·형·자리)과 붙어 있어 한 모듈로 옮기지 않았다.
대신 여기서 그 문장을 소스에서 전부 모아 한 표로 본다: 자리표시 변수(`$목록`·`$값`·`$a` …)가 든 문장은 빠짐없이
"그 문장이 댄 꼴을 실제 식으로 적은 것"(돌려서 서야 한다)이나 "돌려 볼 꼴이 없는 까닭"을 가져야 한다.
문장을 고치거나 새로 쓰면 표와 어긋나 시험이 실패한다 — 서지 않는 꼴을 권하는 문장이 새로 들어오지 못하게 한다
(같은 날 "두 번 정렬하라"·"되풀이는 [x for _ in range(n) …]"가 그렇게 들어왔었다).
값이 파이썬과 같은지는 test_ibl_python_idioms 의 WAYS 가 잰다. 여기는 "서는가"만 본다.
"""
import boot_paths  # noqa: F401
import ast
import re
from pathlib import Path

import pytest

from common.expression_ir import Fault
from test_ibl_python_notation import run

BACKEND = Path(__file__).resolve().parent
FILES = ('common/expression_functions.py', 'common/expression_methods.py', 'common/expression_modules.py',
         'common/expression_ops.py', 'common/expression_parser.py', 'common/expression_python.py',
         'ibl/ibl_v2_analysis.py', 'ibl/ibl_v2_compile.py', 'ibl/ibl_v2_semantic.py')
PLACEHOLDER = re.compile(r'\$[가-힣A-Za-z_{]')      # `$목록`·`$a`·`${식}` — 쓸 꼴을 보여 주는 문장의 표식
VOCAB = '어휘 호출이 있어야 선다'
NOFORM = '쓸 꼴을 대지 않는다'
REQUEST = '식이 아니라 실행 요청·블록 규칙의 설명이다'

VALUES = {'목록': [3, 1, 2],
 '다른목록': [9],
 '글': 'a=b',
 '값': 5,
 '수': 255,
 '레코드': {'a': 1},
 '레코드2': {'b': 2},
 '빈값': None,
 '행': [{'g': 'p', 'n': 3, 'ok': True}, {'g': 'q', 'n': 1, 'ok': False}, {'g': 'p', 'n': 2, 'ok': True}],
 '행들': [[1, 2], [3, 4]],
 '키': ['a', 'b'],
 '낱말': ['b', 'a', 'b'],
 '찾는것': 'p',
 '찾는값': 3,
 '날짜': '2026-12-23',
 '숫자글': '42',
 'a': [1, 2],
 'b': [2, 3],
 'xs': [1, 2],
 'ys': [10, 20],
 'n': 1234.5,
 's': 'ab',
 '봉투': {'items': [1]}}

# 문장(f-문자열이 끼우는 값은 {}로 적는다): [그 문장이 댄 꼴을 실제 식으로 적은 것] 또는 돌려 볼 꼴이 없는 까닭
PROVEN = {
    # 식에 쓴 파이썬 모듈 이름의 거절문 — 대는 꼴이 등록 부품 호출이라 test_ibl_shell_port_repairs 가 실제로 불러 본다.
    'HTML은 [self:script]{id:"HTML뽑기",args:{html:$글,selector:"a"}}로 뜯고, 문자 참조(&amp;)는 [self:script]{id:"글도구",args:{op:"unescape",text:$글}}로 풉니다.': VOCAB,
    'HTML은 [self:script]{id:"HTML뽑기",args:{html:$글,selector:"a"}}로 뜯습니다(op: select·tables·links·text).': VOCAB,
    'YAML 글은 [self:script]{id:"글도구",args:{op:"yaml",text:$글}}로 값이 됩니다(파일은 path).': VOCAB,
    '[self:script]{id:"글도구",args:{op:"b64encode",text:$글}}로 부르세요(풀기는 b64decode).': VOCAB,
    'csv 파일은 [self:read]{path:$경로}가 행으로 읽고 [self:write]{path:$경로,content:$행,format:"csv"}가 씁니다.': VOCAB,
    'sqlite 파일은 [sense:sqlite]{path:$경로,query:"SELECT …"}로 읽습니다(표 목록은 op:"tables").': VOCAB,
    '경로의 끝 이름은 $경로.rsplit("/", 1)[-1], 확장자는 $경로.rsplit(".", 1)[-1], 있는지·크기는 [fn:파일정보]{path:$경로}입니다.': VOCAB,
    '두 글의 다른 줄은 [self:script]{id:"글도구",args:{op:"diff",a:$앞,b:$뒤}}입니다.': VOCAB,
    '압축은 [self:script]{id:"압축",args:{op:"list",path:$경로}}입니다(pack·unpack).': VOCAB,
    '요청은 [sense:http]{url:$주소}(머리말·상태·본문)와 [sense:crawl]{url:$주소}(본문 글)가 맡습니다.': VOCAB,
    '자모가 풀린 한글과 합쳐진 한글은 ==·in·레코드 키에서 같은 값입니다. 글자 자체를 바꾸려면 [self:script]{id:"글도구",args:{op:"normalize",text:$글,form:"NFC"}}입니다.': VOCAB,
    '주소 인코딩은 [self:script]{id:"글도구",args:{op:"quote",text:$글}}, 요청은 [sense:http]{url:$주소}·[sense:crawl]{url:$주소}입니다.': VOCAB,
    '파일 찾기는 [self:file_find]{path:$폴더,pattern:"*.md"}, 한 폴더의 목록은 [self:list]{path:$폴더}입니다.': VOCAB,
    '파일의 지문은 [self:file_find]{path:폴더, pattern:이름, hash:true}의 sha256, 글의 지문은 [self:script]{id:"글도구",args:{op:"sha256",text:$글}}입니다.': VOCAB,
    'filter 조건은 Bool이어야 합니다. 빈 값은 거짓이 아닙니다 — re.search(패턴, $글) != null, len($목록) > 0처럼 물으세요.': [
        '[x for x in ["ab", "cd"] if re.search("a", x) != null]',
        'len($목록) > 0',
    ],
    '없을 수 있는 값입니다(정규식의 묶음·get의 결과 등). coalesce($값, 기본값)으로 채우거나 $값 != null 인지 먼저 물으세요.': [
        '[coalesce(m[1], "").upper() for m in re.finditer("(a)|b", "ab")]',
        '$값 != null',
    ],
    '여러 키로 정렬하려면 묶음을 키로 주세요: sorted($목록, key=lambda r: [r.a, r.b]). 표 동사는 열 목록을 받습니다: >> [table:sort]{by:["a", "b"]}.': [
        'sorted($행, key=lambda r: [r.g, r.n])',
    ],
    'Bool 키는 순서가 없습니다. 조건 값으로 숫자 키를 만드세요: ($r) => $r.조건 ? 0 : 1.': [
        'sorted($행, ($r) => $r.ok ? 0 : 1)',
    ],
    '레코드의 키는 글자라서 {}은(는) 키가 못 됩니다. {}마다의 값은 행 목록으로 두세요: [{키:k, 행:list(g)} for k, g in itertools.groupby(sorted($행, key=f), key=f)]. 하나를 찾을 때는 [r for r in $행 if r.칸 == $찾는것].': [
        '[{키:k, 행:list(g)} for k, g in itertools.groupby(sorted($행, key=lambda r: r.g), key=lambda r: r.g)]',
        '[r for r in $행 if r.g == $찾는것]',
    ],
    '레코드의 키는 글자입니다. 숫자를 말없이 글자로 바꾸지 않습니다. str($키)로 만들고 읽을 때도 글자로 읽으세요.': [
        '{str(x): 1 for x in $목록}',
    ],
    '레코드에 중복 키가 있습니다: {}. 뒤의 값으로 말없이 덮지 않습니다. 키를 unique($목록)로 줄이거나, 세는 것이면 collections.Counter($목록), 묶는 것이면 itertools.groupby(sorted($행, key=f), key=f)를 쓰세요.': [
        '{k: 1 for k in unique($낱말)}',
        'collections.Counter($낱말)',
        '[[k, list(g)] for k, g in itertools.groupby(sorted($행, key=lambda r: r.g), key=lambda r: r.g)]',
    ],
    '$목록 += [값]': [
        '$l = $목록\n$l += [5]\nreturn $l',
    ],
    '$목록 += $다른목록': [
        '$l = $목록\n$l += $다른목록\nreturn $l',
    ],
    '$목록[:n] + [값] + $목록[n:]': [
        '$목록[:1] + [5] + $목록[1:]',
    ],
    '$목록 = sorted($목록)': [
        '$l = sorted($목록)\nreturn $l',
    ],
    '$목록 = reversed($목록)': [
        '$l = reversed($목록)\nreturn $l',
    ],
    '$목록[-1] 과 $목록[:-1]': [
        '[$목록[-1], $목록[:-1]]',
    ],
    '[x for x in $목록 if x != 값]': [
        '[x for x in $목록 if x != 3]',
    ],
    '$목록 = []': [
        '$l = []\nreturn $l',
    ],
    '{**$레코드, 키:값}': [
        '{**$레코드, b: 2}',
    ],
    '$레코드.get("키", 기본값)': [
        '$레코드.get("z", 0)',
    ],
    'f"{$값}"': [
        'f"{$값}"',
    ],
    '$수 % 1 == 0': [
        '$수 % 1 == 0',
    ],
    '겹침 없애기는 unique($목록), 같은 값으로 채우기는 {k: 값 for k in $키}': [
        'unique($목록)',
        '{k: 0 for k in $키}',
    ],
    '$글.isdigit()': [
        '$글.isdigit()',
    ],
    '$글.replace("\t", "    ")': [
        '$글.replace("\t", "    ")',
    ],
    ' 글자로 온 숫자는 number($값)으로 바꾼 뒤 서식을 쓰세요.': [
        'f"{number($숫자글):.1f}"',
    ],
    '목록에 그 값이 없습니다. 있는지는 `값 in $목록`으로 먼저 물으세요.': [
        '3 in $목록',
    ],
    '글에 그 글자가 없습니다. 있는지는 `"글자" in $글`로 먼저 물으세요.': [
        '"a" in $글',
    ],
    '없는 키의 기본값은 $t.get(키, 0)으로 읽습니다.': [
        'collections.Counter($낱말).get("z", 0)',
    ],
    'abs($a - $b) < 0.000001로 쓰세요.': [
        'abs(0.1 + 0.2 - 0.3) < 0.000001',
    ],
    '목록을 자르세요: $목록[시작:끝].': [
        '$목록[0:2]',
    ],
    'reduce(목록, 초깃값, ($누적, $행)=>식)을 쓰세요.': [
        'reduce($목록, 0, ($누적, $줄) => $누적 + $줄)',
    ],
    '날짜는 글자입니다. int($날짜{})로 읽으세요.': [
        'int($날짜[:4])',
    ],
    '{}: {}번째 값이 숫자가 아닙니다: {}. 먼저 거르거나 [number(x) for x in $목록]으로 바꾸세요.': [
        '[number(x) for x in ["1", "2"]]',
    ],
    '{}에는 값이 {}개 이상 필요한데 {}개입니다. len($목록) < {}인 경우를 먼저 가르세요.': [
        'len($목록) < 2',
    ],
    '[[k, len(g)] for k, g in itertools.groupby(sorted($목록))]': [
        '[[k, len(g)] for k, g in itertools.groupby(sorted($목록))]',
    ],
    '{}은(는) 글자나 숫자를 셉니다. 셀 값을 고르세요: {}([r.이름 for r in $목록])': [
        'collections.Counter([r.g for r in $행])',
    ],
    '정규식에 맞는 곳이 없습니다(null). $m == null인지 먼저 물으세요.': [
        '$m = re.search("z", $글)\nreturn $m == null',
    ],
    '레코드의 키는 글자입니다. 글자로 바꿔 세세요: collections.Counter([str(x) for x in $목록])': [
        'collections.Counter([str(x) for x in $목록])',
    ],
    'f"{$수:x}"로 쓰세요.': [
        'f"{$수:x}"',
    ],
    'f"{$수:b}"로 쓰세요.': [
        'f"{$수:b}"',
    ],
    'f"{$수:o}"로 쓰세요.': [
        'f"{$수:o}"',
    ],
    '글자는 str($값), 구조는 json($값)으로 바꿉니다.': [
        'str($값)',
        'json($레코드)',
    ],
    '조각은 $목록[1:3]으로 씁니다.': [
        '$목록[1:3]',
    ],
    '참거짓은 물어서 만듭니다: len($목록) > 0, $값 != null.': [
        'len($목록) > 0',
        '$값 != null',
    ],
    '첫 항목은 [x for x in $목록 if 조건][0]입니다.': [
        '[x for x in $목록 if x > 1][0]',
    ],
    '알 수 없는 내장 함수: {}. {}은(는) 값 뒤에 붙여 부릅니다: $값.{}(…)': [
        '$글.startswith("a")',
    ],
    '알 수 없는 내장 함수: matches. 정규식에 맞는지는 re.search(패턴, $글) != null, 맞은 조각 전부는 find_all($글, 패턴)입니다.': [
        're.search("a", $글) != null',
        'find_all($글, "a")',
    ],
    '조건에는 Bool이 필요합니다. 빈 값은 거짓이 아닙니다 — len($목록) == 0, $값 == null처럼 물으세요. `값 or 기본값`은 coalesce($값, 기본값)입니다.': [
        'len($목록) == 0',
        '$값 == null',
        'coalesce($빈값, 0)',
    ],
    '참거짓은 수가 아닙니다. 개수는 len([x for x in $목록 if 조건]), 0·1로는 (1 if 조건 else 0)으로 쓰세요. ': [
        'len([x for x in $목록 if x > 1])',
        '(1 if $값 > 1 else 0)',
    ],
    '목록은 수가 아닙니다. 목록 펴기는 [y for 행 in $목록 for y in 행], 되풀이는 $목록 * 3(횟수는 정수)입니다. ': [
        '[y for 행 in $행들 for y in 행]',
        '$목록 * 3',
    ],
    '글자 % 값 서식은 없습니다. f"{$값:.2f}"처럼 쓰세요. ': [
        'f"{$값:.2f}"',
    ],
    '변수에 든 글자는 곱하지 않습니다(숫자 글자일 수 있어서). 되풀이는 "".join([$글] * 3)으로 쓰세요. ': [
        '"".join([$글] * 3)',
    ],
    "Text·Number·Bool만 문자열로 바꿀 수 있습니다. 이 값은 null입니다 — 보간·text() 앞에서 coalesce($x, '없음')처럼 기본값을 정하세요.": [
        "text(coalesce($빈값, '없음'))",
    ],
    '빈 목록에는 {}이 없습니다: len($목록) == 0 ? 기본값 : {}($목록)': [
        'len($목록) == 0 ? 0 : max($목록)',
    ],
    'sum은 Number 전용입니다. 글자를 잇는 것은 "".join($목록)입니다.': [
        '"".join($낱말)',
    ],
    '펼침은 `...`이 아니라 별표입니다: 목록 [*$a, 값], 레코드 {**$r, 키:값}.': [
        '[*$목록, 5]',
        '{**$레코드, b: 2}',
    ],
    '`{}` 연산은 없습니다. 레코드 합치기는 {**$a, **$b}, 목록은 union($a, $b)·intersection·difference, 참거짓은 and·or입니다. 비트 연산은 없습니다. 정규식 플래그는 re.M + re.S로 더합니다.': [
        're.findall("^a.b", "a\\nb", re.M + re.S)',
        '{**$레코드, **$레코드2}',
        'union($a, $b)',
        'intersection($a, $b)',
        'difference($a, $b)',
        '$값 > 1 and $값 < 9',
    ],
    '블록은 들여쓰기가 아니라 중괄호로 묶습니다: if 조건 { … }, for $x in $목록 { … }': [
        '$n = 0\nfor $x in $목록 { $n += $x }\nif $n > 0 { $n += 1 }\nreturn $n',
    ],
    '줄 첫 산술 연산자는 앞 식의 계속이 아닙니다. 연산자를 앞줄 끝에 두세요($합 = 1 +\\n  2). 독립된 부호 값은 return -2 또는 ; -2처럼 명시하세요.': [
        '$합 = 1 +\n  2\nreturn $합',
        'return -2',
    ],
    '값의 일부만 바꾸는 대입은 없습니다. 레코드는 $r = {**$r, 키:값}(값으로 정한 키는 $키:값), 목록은 새 목록을 만들어 넣으세요.': [
        '$r = $레코드\n$r = {**$r, b: 2}\nreturn $r',
        '$k = "c"\nreturn {**$레코드, $k: 3}',
    ],
    '필드 이름이 필요합니다: \'{}\'. 목록 위치는 $값[0], 숫자로 시작하거나 기호가 든 필드는 get($값, "필드", null) 또는 $값["필드"]로 읽으세요.': [
        '$목록[0]',
        'get($레코드, "a", null)',
        '$레코드["a"]',
    ],
    '레코드 키는 이름이나 따옴표 문자열입니다. 값으로 정한 키는 {$k: 값}으로 쓰거나 from_entries([[$k, 값]])로 만드세요. 레코드는 keys/values/entries 로 읽으세요.': [
        '$k = "c"\nreturn {$k: 1}',
        '$k = "c"\nreturn from_entries([[$k, 1]])',
        'keys($레코드)',
        'values($레코드)',
        'entries($레코드)',
    ],
    '식을 읽을 수 없습니다: {}. 펼침은 목록 [*$a, 값]과 레코드 {**$r, 키:값} 안에서만 씁니다. zip(*$행들)처럼 행과 열을 바꾸려면 [[행[i] for 행 in $행들] for i in range(len($행들[0]))].': [
        '[*$목록, 5]',
        '{**$레코드, b: 2}',
        '[[행[i] for 행 in $행들] for i in range(len($행들[0]))]',
    ],
    '보간식 안에서는 따옴표를 이스케이프하지 않습니다. ${…} 안의 문자열은 따옴표를 그대로 쓰세요(바깥과 같은 따옴표도 됩니다).': [
        'f"${get($레코드, "a", 0)}"',
    ],
    '보간의 닫는 }가 없습니다. ${ 와 } 의 짝, ${…} 안 문자열의 따옴표 짝을 확인하세요.':
        '쓸 꼴을 대지 않는다',
    '`continue`는 없습니다. 건너뛸 항목은 for의 목록을 [x for x in $목록 if 조건]으로 거르거나 if로 감싸세요.': [
        '$n = 0\nfor $x in [x for x in $목록 if x > 1] { $n += $x }\nreturn $n',
    ],
    '함수는 [def:이름]($인자) { return … }로 정의하고 [fn:이름]{인자:값}으로 부릅니다.': [
        '[def:두배]($수) { return $수 * 2 }\nreturn [fn:두배]{수: 3}',
    ],
    '레코드 키 {}가 글자인지 값인지 알 수 없습니다. 글자면 "{}": …, {}의 값이면 ${}: … 로 쓰세요.': [
        '[{"x": x} for x in $목록]',
        '[{$x: 1} for x in $낱말]',
    ],
    '집합은 없습니다. 레코드는 {이름:$값}, 겹치지 않는 목록은 unique([…])로 쓰세요.': [
        '{이름: $값}',
        'unique([1, 1, 2])',
    ],
    '값.format(이름=…)은 받지 않습니다. 이렇게 쓰세요: f"{$값}"': [
        'f"{$값}"',
    ],
    '{}의 default는 없습니다: len($목록) == 0 ? 기본값 : {}($목록)': [
        'len($목록) == 0 ? 0 : min($목록)',
    ],
    'sum의 start는 목록과 함께 씁니다: sum($목록, start=10)': [
        'sum($목록, start=10)',
    ],
    'map은 목록 하나를 받습니다. 여러 목록은 짝지어 쓰세요: [a + b for a, b in zip($xs, $ys)]': [
        '[a + b for a, b in zip($xs, $ys)]',
    ],
    'filter(None, …)은 빈 값을 거짓으로 봅니다. 조건을 쓰세요: [x for x in $목록 if x != null and x != ""]': [
        '[x for x in $목록 if x != null and x != ""]',
    ],
    '변수에는 $를 붙입니다: ${} = … ($ 없는 이름은 목록 표기·lambda·for가 만든 것만 씁니다.)': [
        '$새이름 = 1\nreturn $새이름',
    ],
    '이 블록의 $i는 반복 차례입니다. for의 이름을 다르게 지으세요.': [
        '$n = 0\nfor $j in $목록 { $n += $j }\nreturn $n',
    ],
    '서식을 읽을 수 없습니다: {}. 예: {$n:,.0f} · {$n:.1%} · {$s:>10}. 서식 안에 변수는 쓸 수 없습니다.': [
        'f"{$n:,.0f}"',
        'f"{$n:.1%}"',
        'f"{$s:>10}"',
    ],
    '진단 path의 Unit·함수 등은 일반 JSON 값이 아닙니다. 필요한 필드를 선택하거나 명시적인 업무 값으로 바꾸세요. 오류 보고서는 catch 안에서 $error.code·kind·message·has_partial·evidence를 선택하고 부분값 생략을 표시하세요. Unit을 포함한 원형 오류는 json() 대신 값을 반환해 value_wire·결과 참조로 보존하세요. 함수 자체는 외부 전송하지 말고 적용해서 얻은 일반 값을 반환하세요.':
        '식이 아니라 실행 요청·블록 규칙의 설명이다',
    '값이 null입니다. $v == null ? null : $v.field 처럼 먼저 분기하세요. get의 기본값은 Record에 키가 없을 때만 적용됩니다.': [
        '$빈값 == null ? null : $빈값.field',
    ],
    '{}입니다. 필요한 글자 필드만 고르거나 구조 전체를 표시하려면 json($v)를 쓰세요.': [
        'json($레코드)',
    ],
    'List입니다. 길이를 확인한 뒤 $v[0]처럼 행을 먼저 고르거나 map으로 각 행을 처리하세요.': [
        '$목록[0]',
    ],
    'Record의 키는 Text여야 합니다. keys($v)로 필드 이름을 확인하세요.': [
        'keys($레코드)',
    ],
    '명사를 콜백으로 넘기려면 [def:이름]($x){ return [noun:이름]{역할:$x} }을 만들어 그 함수를 넘기세요.':
        '어휘 호출이 있어야 선다',
    '종류마다 하는 법이 다른 동사입니다. 메시지에 있는 종류의 사물을 넣거나, 그 종류의 방법을 [def:동사]($대상:"종류"){…}으로 저장하세요. 첫 인자의 이름은 방법마다 같아야 합니다.':
        '어휘 호출이 있어야 선다',
    '왼쪽 이름의 수와 값의 수를 맞추세요. 일부만 필요하면 $값[0]처럼 자리로 읽으세요.': [
        '$목록[0]',
    ],
    '값을 넣으려면 {$이름} 또는 ${식} 으로 쓰세요. 구조 값은 ${json($이름)}. 글자 그대로가 맞으면 f 를 떼세요. 이미 실행했다면 원천을 다시 읽지 말고 resume.run_id를 reuse로 넘겨 표시식만 고치세요.': [
        'f"{$값}"',
        'f"${$값 + 1}"',
        'f"${json($레코드)}"',
    ],
    '평문 문자열은 치환하지 않습니다. 보간은 f"…${식}…" 로 쓰고, 문자 그대로 의도했다면 경고를 무시하세요.': [
        'f"가${$값 + 1}나"',
    ],
    '일반 문자열은 치환하지 않습니다. 값 참조 또는 f 문자열의 ${표현식}으로 옮기거나, 문자 그대로 의도했다면 경고를 무시하세요.': [
        'f"가${$값 + 1}나"',
    ],
    'inputs는 {입력:값}이며 코드는 $입력을 사용합니다. 결과 참조는 inputs:{입력:{"$ref":"결과 id"}}처럼 이름의 값 자리에 둡니다.':
        '식이 아니라 실행 요청·블록 규칙의 설명이다',
    '받는 자리가 없는 호출은 파이프(>>)로 잇지 말고 앞 값을 $x = … 로 받아 인자로 넘기세요. 받는 자리가 있는 호출은 그 자리를 파이프와 명시 인자 가운데 하나로만 채우세요.':
        '어휘 호출이 있어야 선다',
    '줄바꿈은 \\n 또는 삼중 따옴표로 쓰세요. 긴 본문은 inputs:{본문:"…"}로 전달해 $본문을 사용하거나 기존 파일·결과를 참조하세요.': [
        '"가\\n나"',
        '"""가\n나"""',
    ],
    '어휘·함수 참조는 $부품{이름:값}, 내장 함수는 $부품(값), 람다는 두 형식으로 적용합니다.': [
        '$f = lambda x: x + 1\nreturn $f(1)',
        '[def:두배]($수) { return $수 * 2 }\nreturn [fn:두배]{수: 3}',
    ],
    '원천의 요청 한도입니다(원천 장애·결과 없음이 아님). $error.details.retry_after 초 뒤 같은 원천을 다시 부르거나, 급하면 ?? 로 다른 원천을 쓰세요. 같은 호출을 즉시 반복하지 마세요.':
        '어휘 호출이 있어야 선다',
    '블록([try]·[if:]·[case:])의 값은 마지막 문장입니다. 값으로 받으려면 가지 끝의 return 을 떼고 값만 두세요(예: $w = [try] { …; {칸: 값} } [catch] { {칸: 값} }). 함수를 끝내려던 것이면 대입을 떼고 블록만 쓰세요.': [
        '$w = [try] { 1 / 0; {칸: 1} } [catch] { {칸: 0} }\nreturn $w',
    ],
    '문법 전문의 내장 함수 이름을 쓰세요. 지역·저장 함수는 [fn:이름]{인자:값}으로 부르거나 &[fn:이름]으로 전달하며, 목록의 원소마다 부를 때는 [table:each]{ [fn:이름]{인자:$it} }입니다.': [
        '[def:두배]($수) { return $수 * 2 }\nreturn [fn:두배]{수: 3}',
    ],
    '파이프 오른쪽에는 앞 값을 첫 입력으로 받는 호출 하나를 둡니다. 내장 함수·람다는 첫 위치 인자로 받습니다: 값 >> abs(), 값 >> $f(다른값).': [
        '-3 >> abs()',
        '$f = lambda a, b: a + b\nreturn 1 >> $f(2)',
    ],
    '조건·조건 값(?:)·and/or·기본값에는 효과 있는 호출을 넣지 않습니다(순수 계약의 도구·함수·파이프는 가능). 효과 있는 반복은 [table:each] 본문에 두고, 호출 결과를 먼저 $이름=[...]으로 받아 그 변수를 쓰세요. 연산·내장 함수 인자·보간에서는 호출을 그대로 쓸 수 있습니다.':
        '어휘 호출이 있어야 선다',
    '$i는 repeat의 반복 인덱스, $it는 table:each의 현재 항목, $error는 catch의 오류입니다. 그 블록 안에서는 대입할 수 없습니다(블록 밖에서는 보통 이름입니다). 결과를 저장하려면 $result 또는 $image처럼 다른 이름을 사용하세요. each 본문에서 본 바깥 변수도 새 이름에 받거나 each의 반환으로 모으세요.':
        '식이 아니라 실행 요청·블록 규칙의 설명이다',
    '재귀 대신 반복을 쓰세요: 횟수는 [repeat:n]{...}, 누적은 reduce(목록,초기값,($acc,$x)=>...), 원소별 처리는 [table:each]입니다.': [
        '$n = 0\n[repeat:3] { $n += 1 }\nreturn $n',
        'reduce($목록, 0, ($acc, $x) => $acc + $x)',
    ],
    '함수 인자 이름에 $it·$i·$error를 쓰지 마세요. 다른 이름으로 받으세요.':
        '쓸 꼴을 대지 않는다',
    '슬라이스 경계는 정수(음수는 끝에서부터), 간격은 0이 아닌 정수입니다. 예: $목록[0:3], $글[-2:].': [
        '$목록[0:3]',
        '$글[-2:]',
    ],
    '객체·목록의 값에는 식·호출·조합만 씁니다. if·try·repeat 같은 제어 블록은 앞 문장에서 $이름에 받거나 함수 본문에 두세요.':
        '식이 아니라 실행 요청·블록 규칙의 설명이다',
    '{}은(는) 파이프 입력을 받지 않습니다. 앞 단계 값은 $x = … 로 받아 필요한 인자에 넘기세요(예: {인자: $x.text}).':
        '어휘 호출이 있어야 선다',
    '파이프 값은 {}`{}` 자리로 들어가는데 `{}` 를 명시로도 주었습니다. 명시 `{}` 를 빼거나, 파이프를 끊고 $x = … 로 받아 필드로 넘기세요.':
        '어휘 호출이 있어야 선다',
    '이 호출에는 파이프 값이 들어갈 자리가 없습니다. 앞 문장과 >> 로 잇지 말고 줄을 나누세요. 앞 결과가 필요하면 $x = … 로 받아 인자로 넘깁니다.':
        '어휘 호출이 있어야 선다',
    '객체 행 목록 자리에 성공·실패 Result 목록을 넘겼습니다. table:each의 mode:"flat_map"에서 is_ok로 가르고 성공은 [unwrap($it)], 실패는 []를 반환한 뒤 연결하세요. 실패 사유는 원래 결과에서 확인하세요.':
        '어휘 호출이 있어야 선다',
    'on_error:"collect"의 결과는 성공·실패를 담은 Result 목록입니다. 각 원소를 is_ok($r)로 가르고 unwrap($r)·error_of($r)로 풀어 레코드 목록을 만든 뒤 넘기세요. 성공만 이을 때는 table:each mode:"flat_map" 안에서 성공이면 [unwrap($it)], 실패면 []를 반환합니다.':
        '어휘 호출이 있어야 선다',
    '이 입력은 객체 행 목록을 요구합니다. zip/enumerate의 행은 목록입니다. 각 원소를 table:each로 명시적 필드의 레코드로 변환하세요. 원소를 그대로 거르는 일은 [table:filter]{where:($x)=>…}가 문자열·숫자 목록에도 합니다.':
        '어휘 호출이 있어야 선다',
    'find(글, 찾을것)은 못 찾으면 null입니다. 파이썬처럼 못 찾으면 -1인 수를 받으려면 $글.find(찾을것)으로 쓰세요. null을 직접 가르려면 $i == null ? 기본값 : $i + 1.': [
        '$글.find("=")',
        '$i = find($글, "=")\nreturn $i == null ? 0 : $i + 1',
    ],
    'null일 수 있는 피연산자는 같은 값을 직접 검사해 분기하세요: $값 == null ? null : $값 * 2. 별도 상태 변수의 문자열 판정은 원래 필드의 non-null 조건으로 연결해 추론하지 않습니다. null 처리 결과는 과제 기준으로 정하세요.': [
        '$빈값 == null ? null : $빈값 * 2',
    ],
    '목록은 수가 아닙니다. 되풀이는 $목록 * 3, 잇기는 $a + $b, 펴기는 [y for 행 in $목록 for y in 행]입니다.': [
        '$목록 * 3',
        '$a + $b',
        '[y for 행 in $행들 for y in 행]',
    ],
    '메서드를 값으로 넘기지 않습니다. lambda k: $레코드.{}(k)처럼 쓰세요.': [
        'sorted(list($레코드), key=lambda k: $레코드.get(k))',
    ],
    'contains(목록, 값)에는 exact를 쓰지 않습니다. 목록은 값이 같은지로 찾습니다: $찾는값 in $목록': [
        '$찾는값 in $목록',
    ],
    'join은 구분자(Text)와 문자열 목록을 받습니다(순서는 어느 쪽이든). 예: join(", ", ["가", "나"]). 목록의 원소는 Text여야 하니 숫자·레코드는 each에서 text()나 필드로 바꾼 뒤 합치세요. each 결과를 $rows에 받은 뒤 join("\\n", $rows)로 합치세요. $it는 each 본문 안에서만 정의됩니다.': [
        'join(", ", ["가", "나"])',
        'join("\\n", $낱말)',
    ],
    '목록·레코드를 글자로 만드는 것은 json($값)입니다. 한 필드만이면 필드를 고르세요(오류 값은 $error.message).': [
        'json($레코드)',
        '[try] { return 1 / 0 } [catch] { return $error.message }',
    ],
    'isinstance가 가르는 종류는 dict·list·str·bool·(int, float)입니다: isinstance($값, dict), isinstance($값, (list, dict)). null은 $값 == null로 묻습니다.': [
        'isinstance($레코드, dict)',
        'isinstance($목록, (list, dict))',
        '$빈값 == null',
    ],
    '값의 종류는 isinstance($값, dict)처럼 묻습니다(dict·list·str·bool·(int, float)).': [
        'isinstance($레코드, dict)',
        'isinstance($값, (int, float))',
        '[isinstance($글, str), isinstance($값, bool), isinstance($목록, list)]',
    ],
    '숫자는 한 종류입니다. 정수와 실수를 가르지 않고 isinstance($값, (int, float))로 묻습니다.': [
        'isinstance($값, (int, float))',
    ],
    "null일 수 있는 값은 기본값을 정해 넘기세요: str(coalesce($값, '-'))": [
        "str(coalesce($빈값, '-'))",
    ],
    ' 레코드 봉투의 행 목록은 .items로 꺼내 전달하세요. 레코드의 키를 차례로 보려면 list($레코드)입니다.': [
        '$봉투.items',
        'list($레코드)',
    ],
    ' 글자의 낱자는 list($글)로 만드세요.': [
        'list($글)',
    ],
    ' 빈 값은 거짓이 아닙니다: len($목록) == 0, $값 == null처럼 물으세요. `값 or 기본값`은 coalesce($값, 기본값)입니다.': [
        'len($목록) == 0',
        '$값 == null',
        'coalesce($빈값, 0)',
    ],
    '값을 고르는 분기는 `조건 ? 값1 : 값2`입니다. 예: ($a,$r)=>$r.n > $a ? $r.n : $a': [
        'reduce($행, 0, ($a,$r)=>$r.n > $a ? $r.n : $a)',
    ],
    '파이프 전체를 앞 문장 $변환 = 목록 >> [table:each]{...}에 받고 현재 식에는 $변환을 쓰세요. 람다 안의 순수 목록 변환은 reduce($목록,[],($누적,$행)=>$누적+[$행.필드])로 표현할 수 있습니다.': [
        'reduce($행,[],($누적,$줄)=>$누적+[$줄.n])',
    ],
    '이 문자열의 $변수.필드는 판본 2에서 문자 그대로입니다. 값 참조나 f 문자열의 ${표현식}을 사용하세요.': [
        'f"${$레코드.a}"',
    ],
    '평문 문자열의 {$이름}·${…}은 보간되지 않고 문자 그대로입니다. 보간은 f"…${식}…" 만입니다.': [
        'f"가${$값}나"',
    ],
    '미지정 입력 ${} 은 호출 인자 자리(인자 생략)와 f-문자열 보간(빈 문자열)에서만 쓸 수 있습니다.':
        '식이 아니라 실행 요청·블록 규칙의 설명이다',
    '기본값 식은 호출 전에 따로 평가되어 다른 인자를 볼 수 없습니다. 인자에 따라 정해지는 값은 기본값 인자로 두지 말고 함수 본문에서 계산하세요(예: $최종 = $가격 * (1 - $율)).': [
        '[def:값매김]($가격, $율) { $최종 = $가격 * (1 - $율); return $최종 }\nreturn [fn:값매김]{가격: 100, 율: 0.1}',
    ],
    '정의되지 않은 값: ${}':
        '쓸 꼴을 대지 않는다',
    '읽기 전용 바인딩: ${}':
        '쓸 꼴을 대지 않는다',
    '${} 에 대입하는 블록의 모든 경로가 return 으로 끝납니다 — return 은 블록이 아니라 함수 전체를 끝내므로 ${} 은 값을 받지 못하고 이 뒤의 문장은 실행되지 않습니다.':
        '쓸 꼴을 대지 않는다',
    'f-문자열 안의 $이름 이 보간 자리({$이름}·${식}) 밖에 있어 보간되지 않고 문자 그대로 남습니다.': [
        'f"{$값}·${$값 + 1}"',
    ],
    'null일 수 있는 값은 기본값을 정해 넣으세요: f"{coalesce($값, \'-\')}". `??`는 실패에만 듣고 null에는 듣지 않습니다.': [
        'f"{coalesce($빈값, \'-\')}"',
    ],
    '목록·레코드를 통째로 넣으려면 json($값), 목록을 이어 넣으려면 ", ".join($목록), 레코드는 필드를 골라 넣으세요.': [
        'json($레코드)',
        '", ".join($낱말)',
    ],
}


def _text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(part.value if isinstance(part, ast.Constant) else '{}' for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        if left is not None or right is not None:
            return ('{}' if left is None else left) + ('{}' if right is None else right)
    return None


def sentences():
    """아홉 파일의 글자값 가운데 자리표시 변수와 한글이 든 것 — 설명글(docstring)은 뺀다."""
    found = []

    def visit(node, skip):
        if id(node) in skip:
            return
        text = _text(node)
        if text is not None:
            if PLACEHOLDER.search(text) and re.search('[가-힣]', text) and text not in found:
                found.append(text)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, skip)

    for name in FILES:
        tree = ast.parse((BACKEND / name).read_text())
        skip = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
        visit(tree, skip)
    return found


def test_every_sentence_that_shows_a_form_is_in_the_table():
    found = set(sentences())
    new, gone = sorted(found - set(PROVEN)), sorted(set(PROVEN) - found)
    assert not new, '표에 없는 안내 문장 — 그 문장이 댄 꼴을 실제 식으로 적어 PROVEN 에 넣으라:\n' + '\n'.join(new)
    assert not gone, '소스에 없는 문장 — PROVEN 에서 빼거나 고친 문장으로 바꾸라:\n' + '\n'.join(gone)


def test_exemptions_give_one_of_the_known_reasons():
    assert {way for way in PROVEN.values() if isinstance(way, str)} <= {VOCAB, NOFORM, REQUEST}


@pytest.mark.parametrize('way', sorted({way for ways in PROVEN.values() if not isinstance(ways, str) for way in ways}))
def test_the_form_a_sentence_names_stands(way):
    try:
        result = run(way if 'return ' in way else f'return {way}', VALUES)
    except Fault as fault:
        pytest.fail(f'안내가 댄 꼴이 거절된다: {way} — {fault}')
    assert result.get('success'), f'안내가 댄 꼴이 거절된다: {way} — {result.get("error")}'
