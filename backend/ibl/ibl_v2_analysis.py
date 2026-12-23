"""Compiler diagnostics and bounded, non-executing expression observations."""
from urllib.parse import quote

from ibl_v2_ir import Fault, Node, digest, span
from ibl_v2_types import Type, UNKNOWN, NUMBER, TEXT, BOOL, NULL, MATCH_FIELDS, join, alternatives
from ibl_v2_expr import number


# 공통 값 경계가 판정한 원인을 사용한다. 오류 문장을 다시 해석하지 않는다.
JSON_RUNTIME_HINTS = {
    "CALLABLE_REQUIREMENT": "함수의 declared_requirements에 맞는 인자 방식·반환 타입·효과를 가진 콜백을 전달하세요.",
    "precision_loss": "자릿수가 긴 정확한 소수는 JSON 숫자로 전달하면 정밀도를 잃습니다. round(값, 자릿수)로 자릿수를 정하세요. 원값 그대로가 필요할 때만 text()를 씁니다.",
    "unsupported_type": "진단 path의 Unit·함수 등은 일반 JSON 값이 아닙니다. 필요한 필드를 선택하거나 명시적인 업무 값으로 바꾸세요. "
                        "오류 보고서는 catch 안에서 $error.code·kind·message·has_partial·evidence를 선택하고 부분값 생략을 표시하세요. "
                        "Unit을 포함한 원형 오류는 json() 대신 값을 반환해 value_wire·결과 참조로 보존하세요. "
                        "함수 자체는 외부 전송하지 말고 적용해서 얻은 일반 값을 반환하세요.",
    "duplicate_key": "JSON 원문의 중복 키를 확인하고 어떤 값을 보존할지 명시하세요. 파싱 후 덮어써진 값을 정상 결과로 사용하지 마세요.",
    "cycle": "진단 path에서 같은 컨테이너를 다시 가리킵니다. 순환 연결을 명시적인 식별자·참조로 바꾸거나 필요한 필드만 선택하세요.",
    "nonfinite_number": "NaN·Infinity는 JSON 숫자가 아닙니다. 원 계산을 확인하고, 미확인 값은 원인과 함께 명시적으로 표현하세요.",
}

RESULT_JSON_HINT = (
    'Result는 성공·실패를 감싼 값입니다. is_ok로 구분하고 성공은 unwrap, 실패는 '
    'error_of로 필요한 필드를 선택한 뒤 json()에 전달하세요. '
    '원형 Result는 json() 대신 반환하여 value_wire·결과 참조로 보존할 수 있습니다.')


def runtime_hint(fault):
    """Give cause-specific advice without changing the value rejection contract."""
    actual = fault.details.get("ibl_type")
    if actual and fault.code in {"FIELD_TYPE", "RECORD_REQUIRED", "TEXT_REQUIRED"}:
        if actual == "Null":
            return ("값이 null입니다. $v == null ? null : $v.field 처럼 먼저 분기하세요. "
                    "get의 기본값은 Record에 키가 없을 때만 적용됩니다.")
        if fault.code == "TEXT_REQUIRED" and actual in ("Record", "List"):
            return f"{actual}입니다. 필요한 글자 필드만 고르거나 구조 전체를 표시하려면 json($v)를 쓰세요."
        if actual == "List":
            return "List입니다. 길이를 확인한 뒤 $v[0]처럼 행을 먼저 고르거나 map으로 각 행을 처리하세요."
        if actual == "Record":
            return "Record의 키는 Text여야 합니다. keys($v)로 필드 이름을 확인하세요."
        if fault.code != "TEXT_REQUIRED":
            return f"{actual}입니다. 필드를 읽으려면 Record가 필요합니다. 반환 계약과 선택한 경로를 확인하세요."
    if fault.code not in {"NON_JSON_RESULT", "NONFINITE_RESULT"}:
        return None
    if (fault.details.get('reason') == 'unsupported_type'
            and fault.details.get('value_type') in ('Result', 'ResultValue')):
        return RESULT_JSON_HINT
    return JSON_RUNTIME_HINTS.get(
        fault.details.get("reason"),
        "진단의 경로와 값 타입을 확인하고 JSON으로 표현할 값을 명시적으로 선택하세요.")

def _unordered(typ):
    """순서가 없는 형이 들었는가 — 묶음은 자리마다 본다(2026-12-23: 묶음과 사물에는 순서가 있다)."""
    for one in alternatives(typ):
        if one.kind in ('Record', 'Bool', 'Unit', 'Callable', 'Result'):
            return True
        if one.kind == 'List' and one.item is not None and _unordered(one.item):
            return True
    return False


HINTS = {
    # 명사 — 고치는 법은 언제나 "어느 역할에 무엇을" 이다.
    "UNKNOWN_NOUN": "메시지의 있는 명사 가운데 고르거나, 같은 프로그램에 [noun:이름](역할){…}으로 정의하세요. 동작은 [node:action], 함수는 [fn:이름]입니다.",
    "UNKNOWN_ROLE": "메시지의 있는 역할 이름을 쓰세요. 행의 보통 값(날짜·수)은 역할이 아니므로 값.items의 행에서 읽습니다.",
    "KIND": "그 역할의 종류인 사물을 넣으세요. 식별자를 알면 thing(\"종류\", 식별자), 다른 종류에서 출발하면 두 종류를 잇는 명사를 먼저 부르고 .역할로 고릅니다.",
    "ROLE_AMBIGUOUS": "같은 종류의 역할이 둘 이상입니다. 파이프 대신 [noun:이름]{역할:값}처럼 역할 이름을 쓰세요.",
    "NEEDS_ROLE": "이 명사는 전체를 셀 수 없는 원천에서 읽습니다. 메시지의 역할 가운데 하나를 아는 사물로 채우세요.",
    "QUANTIFIER_NEEDS_ROLE": "every·atleast·none·through는 답할 역할이 있어야 셉니다. 호출 바로 뒤에 .역할을 붙이세요.",
    "QUANTIFIER_MIX": "한 호출에는 한정을 하나만 씁니다. 두 조건이면 호출을 둘로 나누고 intersection으로 겹치세요.",
    "EMPTY_EVERY": "빈 묶음의 \"모두\"는 아무것이나 참이 됩니다. 묶음을 만든 앞 단계가 왜 0건인지 확인하거나 [if:len(묶음)>0]으로 나누세요.",
    "INCOMPLETE_NONE": "원천을 다 읽지 못하면 \"없다\"고 말할 수 없습니다. 범위를 좁혀 끝까지 읽거나, 읽은 범위 안의 결과라고 밝히고 difference로 계산하세요.",
    "NULL_ROLE": "식별자가 없는 사물입니다. 식별된 것만 filter로 거르세요. 조건을 빼려는 뜻이면 그 역할을 쓰지 않습니다.",
    "NOUN_ROW": "명사의 본문은 역할 칸마다 thing(…)이 든 행의 목록을 돌려줍니다. 식별자가 없는 행은 본문에서 빼세요.",
    "NOUN_EFFECT": "명사는 물으면 답하는 이름이라 본문은 읽기·계산만 합니다. 쓰기·보내기는 명사의 답을 받아 부르는 쪽에서 하세요.",
    "NOUN_REFERENCE": "명사를 콜백으로 넘기려면 [def:이름]($x){ return [noun:이름]{역할:$x} }을 만들어 그 함수를 넘기세요.",
    "SUPPOSE": "[suppose:{명사:{add:[행], remove:[행]}}]{…} 또는 {rows:[행]} 모양입니다. 행은 그 명사의 역할 칸을 가진 레코드입니다.",
    "METHOD": "종류마다 하는 법이 다른 동사입니다. 메시지에 있는 종류의 사물을 넣거나, 그 종류의 방법을 [def:동사]($대상:\"종류\"){…}으로 저장하세요. 첫 인자의 이름은 방법마다 같아야 합니다.",
    "UNDECIDED_NOUN": "재는 법이 정해지지 않은 개념입니다. 값을 지어내지 마세요. 시험 삼아 계산하려면 [suppose:{명사:{rows:[행]}}]{…}, 뜻을 정하려면 미정인 점을 사용자에게 보여 주고 답을 받아 같은 이름으로 본문을 저장합니다.",
    "UNDECIDED_SHADOW": "미정인 점을 정하는 선택이면 사용자에게 보여 주세요. 시험 삼아 계산하는 것이면 본문 대신 [suppose:{명사:{rows:[행]}}]{…}을 쓰면 답에 가정이라고 표시됩니다.",
    "SUPPOSE_EFFECT": "가정은 셈입니다. 블록에서 답만 받아 나온 뒤, 실제 세계를 다시 확인하고 쓰세요.",
    "NO_DATE": "기간(부터·까지)은 행의 날짜 열을 봅니다. 때가 있는 명사로 묻거나, 내 명사라면 본문이 돌려주는 행에 날짜:\"2026-12-01\" 꼴의 열을 더하세요.",
    "NO_LINEAGE": "why는 명사가 낸 묶음과 그 안의 사물에 답합니다. 보통 목록으로 바꾸기 전의 값을 넘기세요.",
    "APART_CONFLICT": "한 행이 같은 번호를 서로 다른 둘로 가리킵니다. [self:workflow]{op:\"same\"}로 지금 기록을 보고, 어느 쪽인지 모르면 사용자에게 물으세요.",
    "NON_JSON_RESULT": JSON_RUNTIME_HINTS['unsupported_type'] + ' ' + RESULT_JSON_HINT,
    "RECORD_RELATION_LIMIT": "확장할 레코드 후보를 조건으로 먼저 좁히거나 필요한 공통 필드를 선택하세요. 후보별 나머지 필드는 실행 때 확인합니다.",
    "REQUIREMENT_CONFLICT": "같은 입력의 무조건 요구를 함께 만족시킬 수 없습니다. 별개 입력으로 나누거나 조건/복구 경계를 명시하세요.",
    "CALLABLE_REQUIREMENT": "함수의 declared_requirements에 맞는 인자 방식·반환 타입·효과를 가진 콜백을 전달하세요.",
    "UNPACK": "왼쪽 이름의 수와 값의 수를 맞추세요. 일부만 필요하면 $값[0]처럼 자리로 읽으세요.",
    "FORMAT_UNINTERPOLATED": "값을 넣으려면 {$이름} 또는 ${식} 으로 쓰세요. 구조 값은 ${json($이름)}. 글자 그대로가 맞으면 f 를 떼세요. 이미 실행했다면 원천을 다시 읽지 말고 resume.run_id를 reuse로 넘겨 표시식만 고치세요.",
    "NOT_FOUND": "요청한 파일·디렉토리가 없습니다. 경로를 확인하거나 원천을 다시 요청하세요. 선택 자료라면 catch로 부재를 명시하세요.",
    "TARGET_NODE": "@별칭 노드 지정은 [node:action]{…}@별칭 처럼 도구 호출 바로 뒤에만 씁니다. 함수 호출·each 블록은 지정하는 몸 없이 현재 몸에서 돕니다.",
    "UNSPECIFIED_INPUT": "선언됐지만 제공되지 않은 표면 입력(declared_inputs − inputs)은 호출 인자 자리(인자 생략)와 f-문자열 보간(빈 문자열)에서만 쓸 수 있습니다. 값이 필요하면 표면 입력에 default 를 선언하거나 호출 앞 문장에서 조건 값으로 정하세요.",
    "LITERAL_BRACE": "평문 문자열은 치환하지 않습니다. 보간은 f\"…${식}…\" 로 쓰고, 문자 그대로 의도했다면 경고를 무시하세요.",
    "PARALLEL_RESOURCE_UNKNOWN": "효과 미상 호출은 가지별 자원을 알 수 없어 병렬 입장에서 거절됩니다. 순차로 돌리거나 효과를 선언한 등록 스크립트(script.md)를 쓰세요.",
    "LITERAL_DOLLAR": "일반 문자열은 치환하지 않습니다. 값 참조 또는 f 문자열의 ${표현식}으로 옮기거나, 문자 그대로 의도했다면 경고를 무시하세요.",
    "RECORD_LENGTH": "len(Record)는 필드 수입니다. items 목록의 행 수는 len(값.items), 목록 자체는 len(값)을 쓰세요. 내부 목록 필드는 반환 계약으로 확인하세요. 필드 수를 의도했다면 현재 결과가 맞습니다.",
    "INPUTS": 'inputs는 {입력:값}이며 코드는 $입력을 사용합니다. 결과 참조는 inputs:{입력:{"$ref":"결과 id"}}처럼 이름의 값 자리에 둡니다.',
    "UNBOUND": "이 위치 전에 값을 정의하거나 함수의 명시 인자로 전달하세요.",
    "UNORDERED": "정렬 키는 수·글자·시각·사물이거나 그런 값의 묶음입니다. 여러 키는 key=lambda r: [r.a, r.b], 레코드는 견줄 칸을 고르고 Bool은 조건 값으로 0/1로 바꾸세요.",
    "MISSING_FIELD": "입력·반환 필드를 확인하세요. 선택 필드는 has/get으로 처리하세요.",
    "FIELD_TYPE": "실제 반환 타입을 확인하세요. List는 직접 인덱싱하고, Record는 행 목록이 있는 필드를 선택한 뒤 인덱싱합니다.",
    "RESUME_CHANGED": "resume은 원래 소스·입력·의존성·권한이 같은 실행에만 씁니다. 다른 프로그램은 같은 문맥의 reuse로 앞 실행의 읽기를 쓰거나 새로 실행하세요. 외부 쓰기를 반복하기 전 실행 기록을 확인하세요.",
    "RESUME_NOT_FOUND": "현재 주체·프로젝트에서 반환받은 실행 핸들인지 확인하세요. 없거나 정리된 기록으로는 재개할 수 없습니다.",
    "REUSE_NOT_FOUND": "현재 주체·프로젝트의 이전 실행 핸들을 사용하세요. 기록이 없으면 reuse를 빼고 새로 조회하세요.",
    "REUSE_ARGUMENT": "다른 프로그램(고친 것이든 새로 짠 것이든)에서 앞 실행의 읽기를 쓰면 reuse:{run_id:이전_핸들}, 같은 프로그램을 이어 돌리면 resume:{run_id:핸들} 중 하나만 지정하세요.",
    "RESUME_ARGUMENT": "resume에는 해당 실행이 반환한 run_id만 지정하세요.",
    "RESUME_BUSY": "원 실행이 끝날 때까지 기다린 뒤 같은 핸들로 재개하세요. 동시에 실행하지 마세요.",
    "REUSE_BUSY": "원 실행이 끝난 뒤 읽기 영수증을 재사용하세요.",
    "JOURNAL_IO": "실행 기록 저장소의 접근·상태를 확인하세요. 영수증을 확인하기 전 외부 쓰기를 반복하지 마세요.",
    "VALUE_PROTOCOL": "값 전송 경계에서 지원하지 않는 타입입니다. 기존 실행 여부는 실행 기록을 확인하세요. 같은 오류가 반복되면 문법을 바꾸며 재시도하지 말고 실행 기반 오류로 보고하세요.",
    "TYPE": "기대 타입과 실제 타입을 비교하고 값을 만드는 호출부터 확인하세요.",
    "NUMBER_REQUIRED": "숫자로 관측할 수 있는 값인지 확인하세요. 구조·산문은 숫자가 아닙니다.",
    "MISSING_ARGUMENT": "함수·도구 서명의 필수 인자를 명시하세요.",
    "UNKNOWN_ARGUMENT": "현재 판본의 서명에 선언된 인자 이름을 사용하세요.",
    # 경우가 둘이다(pipe_collision_message). 컴파일 진단은 pipe_collision_hint 로 경우에 맞는 한 문장을 싣고,
    # 코드만 아는 소비자는 두 경우를 다 말하는 이 문장을 본다 — 옛 문장은 받는 자리가 없는 호출에서 어긋났다(에피소드 6756).
    "PIPE_COLLISION": "받는 자리가 없는 호출은 파이프(>>)로 잇지 말고 앞 값을 $x = … 로 받아 인자로 넘기세요. 받는 자리가 있는 호출은 그 자리를 파이프와 명시 인자 가운데 하나로만 채우세요.",
    "REPEAT_COUNT": "반복 횟수에는 0 이상의 정수를 사용하세요.",
    "SYNTAX": "표시된 구문 경계를 수정한 뒤 프로그램 전체를 다시 검사하세요.",
    "STRING_LITERAL": '줄바꿈은 \\n 또는 삼중 따옴표로 쓰세요. 긴 본문은 inputs:{본문:"…"}로 전달해 $본문을 사용하거나 기존 파일·결과를 참조하세요.',
    "UNOBSERVED_FIELD": "describe로 계약을 조회하거나 작은 입력으로 한 번 실행해 실제 필드 이름을 확인하세요. 선택 필드는 has/get을 쓰세요.",
    # 컴파일 진단은 코드마다 고치는 법을 말한다 — 범용 문구로 떨어지는 코드는 가드가 막는다(70회차 F70-1).
    "ARGUMENT_CONTRACT": "describe로 이 액션의 인자 관계(함께 필요한 인자·택일·범위)를 확인하고 호출 인자를 맞추세요.",
    "ARITHMETIC": "산술은 Number끼리만 합니다. 글자로 된 숫자는 number(...)로 바꾸고, 목록·레코드는 필드를 골라 계산하세요.",
    "ARGUMENT_STYLE": "어휘·함수 참조는 $부품{이름:값}, 내장 함수는 $부품(값), 람다는 두 형식으로 적용합니다.",
    "ARITY": "내장 함수의 인자 개수를 확인하세요. 선택 인자는 뒤에서부터 생략합니다.",
    "RATE_LIMITED": "원천의 요청 한도입니다(원천 장애·결과 없음이 아님). $error.details.retry_after 초 뒤 같은 원천을 다시 부르거나, 급하면 ?? 로 다른 원천을 쓰세요. 같은 호출을 즉시 반복하지 마세요.",
    "BIND_RETURNS": "블록([try]·[if:]·[case:])의 값은 마지막 문장입니다. 값으로 받으려면 가지 끝의 return 을 떼고 값만 두세요(예: $w = [try] { …; {칸: 값} } [catch] { {칸: 값} }). 함수를 끝내려던 것이면 대입을 떼고 블록만 쓰세요.",
    "BUILTIN": "문법 전문의 내장 함수 이름을 쓰세요. 지역·저장 함수는 [fn:이름]{인자:값}으로 부르거나 &[fn:이름]으로 전달하며, 목록의 원소마다 부를 때는 [table:each]{ [fn:이름]{인자:$it} }입니다.",
    "CONCURRENCY": "each의 parallel은 1~8 사이의 정수 리터럴입니다.",
    "DUPLICATE_LIBRARY": "저장 정의·관용구 가운데 이 이름이 둘 이상입니다. [self:workflow]{op:\"list\"}로 같은 이름의 저장본을 찾아 하나를 새 이름으로 다시 저장하거나 지우세요. 겹친 이름만 부를 수 없고 다른 함수는 영향이 없습니다.",
    "DUPLICATE_FUNCTION": "같은 범위의 정의 이름은 하나만 둡니다. 역할이 다르면 이름을 바꾸고, 고친 정의라면 옛 정의를 지우세요.",
    "EACH_COLLECT": "on_error:\"collect\"는 기본 map 모드에서만 씁니다. flat_map·effect에서 실패를 모으려면 본문을 [try]로 감싸세요.",
    "EACH_MODE": "each mode는 map·flat_map·effect, on_error는 stop·collect 중 하나의 리터럴입니다.",
    "FINALLY_RETURN": "finally는 정리만 합니다. 반환은 try 본문이나 catch에서 하세요.",
    "FORMAT_TYPE": "보간에는 Text·Number·Bool만 넣습니다. 목록은 join(\", \", 목록), 레코드는 필드를 골라 넣고, Unit·null일 수 있는 값은 먼저 분기하세요.",
    "FUNCTION": "같은 프로그램에 [def:이름]으로 정의하거나 저장된 함수 이름을 확인하세요. 도구 액션은 [node:action]으로 부릅니다.",
    "IR": "지원하지 않는 구문입니다. 같은 뜻을 현재 문법(문법 전문)의 문장으로 다시 쓰고, 반복되면 실행 기반 오류로 보고하세요.",
    "PARALLEL_WRITE_CONFLICT": "병렬 가지·each 병렬 반복이 같은 자원에 쓰면 최종 내용이 실행마다 달라집니다. 순차로 쓰거나(;·기본 each) 가지마다 다른 파일에 쓴 뒤 합치세요.",
    "PARAMETERS": "람다 인자 이름은 서로 달라야 합니다.",
    "PIPE_TARGET": "파이프 오른쪽에는 앞 값을 첫 입력으로 받는 호출 하나를 둡니다. 내장 함수·람다는 첫 위치 인자로 받습니다: 값 >> abs(), 값 >> $f(다른값).",
    "PURE_EXPRESSION": "조건·조건 값(?:)·and/or·기본값에는 효과 있는 호출을 넣지 않습니다(순수 계약의 도구·함수·파이프는 가능). 효과 있는 반복은 [table:each] 본문에 두고, 호출 결과를 먼저 $이름=[...]으로 받아 그 변수를 쓰세요. 연산·내장 함수 인자·보간에서는 호출을 그대로 쓸 수 있습니다.",
    "READONLY": "$i는 repeat의 반복 인덱스, $it는 table:each의 현재 항목, $error는 catch의 오류입니다. 그 블록 안에서는 대입할 수 없습니다(블록 밖에서는 보통 이름입니다). 결과를 저장하려면 $result 또는 $image처럼 다른 이름을 사용하세요. each 본문에서 본 바깥 변수도 새 이름에 받거나 each의 반환으로 모으세요.",
    "RECURSION": "재귀 대신 반복을 쓰세요: 횟수는 [repeat:n]{...}, 누적은 reduce(목록,초기값,($acc,$x)=>...), 원소별 처리는 [table:each]입니다.",
    "RESERVED": "함수 인자 이름에 $it·$i·$error를 쓰지 마세요. 다른 이름으로 받으세요.",
    "SLICE_BOUND": "슬라이스 경계는 정수(음수는 끝에서부터), 간격은 0이 아닌 정수입니다. 예: $목록[0:3], $글[-2:].",
    "STATIC_OPTION": "each의 mode·on_error·parallel은 실행 전에 정해져야 합니다. 변수 대신 리터럴로 명시하세요.",
    "UNSUPPORTED_ADAPTER": "현재 판본 계약이 있는 액션만 부를 수 있습니다. describe로 사용 가능한 액션과 계약을 확인하세요.",
    "VALUE_EXPRESSION": "객체·목록의 값에는 식·호출·조합만 씁니다. if·try·repeat 같은 제어 블록은 앞 문장에서 $이름에 받거나 함수 본문에 두세요.",
    "UNIT_RETURN_PATH": "값을 돌려주는 경로와 아무것도 돌려주지 않는 경로가 섞였습니다. [else] 가지나 마지막 return을 두세요. 효과만 하는 함수라면 값 return을 빼세요.",
}


def constant_value(node, depth=0, *, partial_records=False, partial_lists=False, bindings=None):
    """Observe literals, proven bindings and bounded arithmetic; never execute calls."""
    from ibl_callable_contract import UNRESOLVED
    if depth > 16:
        return UNRESOLVED
    if node.kind == 'ref':
        return (bindings or {}).get(node.data['name'], UNRESOLVED)
    if node.kind == 'binary' and node.data['op'] in ('+', '-', '*', '/', '//', '%'):
        from common.expression_ops import binary
        from ibl_v2_ir import Fault
        left = constant_value(node.data['left'], depth + 1, bindings=bindings)
        right = constant_value(node.data['right'], depth + 1, bindings=bindings)
        # Bounded numeric folding only: no allocation-heavy list/text/power evaluation.
        if any(v is UNRESOLVED or type(v) not in (int, float) or abs(v) > 10**12
               for v in (left, right)):
            return UNRESOLVED
        try:
            return binary(node.data['op'], left, right)
        except (Fault, ArithmeticError, ValueError):
            return UNRESOLVED
    if node.kind == 'literal':
        return node.data['value']
    if node.kind == 'unary' and node.data['op'] in ('+', '-'):
        # 음수 리터럴은 파서에서 부호+숫자다. 부호 때문에 이미 아는 하한 위반을
        # 동적 값으로 취급하면 앞선 외부 호출이 끝난 뒤에야 실패한다.
        value = constant_value(node.data['value'], depth + 1, bindings=bindings)
        if value is UNRESOLVED:
            return UNRESOLVED
        from common.expression_ops import number
        from ibl_v2_ir import Fault
        try:
            value = number(value)
            return -value if node.data['op'] == '-' else value
        except Fault:
            return UNRESOLVED  # 타입 오류는 기존 타입 검사기가 보고한다.
    if node.kind == 'list':
        if partial_lists:
            # 구조 검사에만 쓴다. 일부 행이나 인용이 동적이어도 다른 칸의 키는 확인할 수 있다.
            return [constant_value(v, depth + 1, partial_records=True, partial_lists=True, bindings=bindings)
                    for v in node.data['values']]
        values = [constant_value(v, depth + 1, bindings=bindings) for v in node.data['values']]
        return UNRESOLVED if any(v is UNRESOLVED for v in values) else values
    if node.kind == 'record':
        # 레코드 리터럴도 관측한다(75회차 후속): 옛 판은 `config:{repeat:"매일"}` 을 미상으로 봐 check 가
        # 값 검사를 건너뛰었다 — 등록 런타임은 같은 값을 거절했다. 모르는 전개(...$x)가 섞이면 미상.
        fields = {}
        for key, child in node.data.get('entries', node.data.get('fields', {}).items()):
            value = constant_value(child, depth + 1, partial_records=partial_records,
                                   partial_lists=partial_lists, bindings=bindings)
            if key is None:
                if not isinstance(value, dict):
                    # Both complete and partial observations must preserve an
                    # unresolved spread; it may supply/replace any selector.
                    return UNRESOLVED
                fields.update(value)
            else:
                fields[key] = value
        return UNRESOLVED if not partial_records and any(v is UNRESOLVED for v in fields.values()) else fields
    return UNRESOLVED


def location(source, source_map, node):
    """Local coordinates in the submitted source or the linked definition.

    Keep source_span's combined offsets for existing consumers. location is the
    human/AI-facing source identity; offsets are Unicode code points, not UTF-16.
    """
    entry = next((s for s in reversed(source_map)
                  if s['start'] <= node.start <= s['end']), source_map[0])
    text = source[entry['start']:entry['end']]
    start = max(0, node.start - entry['start'])
    end = min(len(text), max(start, node.end - entry['start']))
    pos = span(text, Node('location', start, end))
    name = entry['name']
    return {**pos, 'source': name,
            'uri': 'ibl://program' if name == '<program>' else 'ibl://function/' + quote(name, safe=''),
            'end_line': text.count('\n', 0, end) + 1,
            'end_column': end - text.rfind('\n', 0, end),
            'offset_encoding': 'unicode-codepoints'}


def pipe_collision_message(callee, receiver):
    """PIPE_COLLISION 은 처방이 다른 두 경우다 — 받는 자리가 없는 호출, 받는 자리를 명시로도 채운 호출.
    어느 자리인지 말하지 않으면 고칠 방향이 안 읽힌다(72회차 후속: 예약 do 의 notify_user message)."""
    if receiver is None:
        return (f"{callee or '이 호출'}은(는) 파이프 입력을 받지 않습니다. 앞 단계 값은 $x = … 로 받아 "
                f"필요한 인자에 넘기세요(예: {{인자: $x.text}}).")
    where = f"{callee}의 " if callee else ""
    return (f"파이프 값은 {where}`{receiver}` 자리로 들어가는데 `{receiver}` 를 명시로도 주었습니다. "
            f"명시 `{receiver}` 를 빼거나, 파이프를 끊고 $x = … 로 받아 필드로 넘기세요.")


def pipe_collision_hint(receiver):
    """진단의 hint 도 message 와 같은 경우를 말한다."""
    if receiver is None:
        return ("이 호출에는 파이프 값이 들어갈 자리가 없습니다. 앞 문장과 >> 로 잇지 말고 줄을 나누세요. "
                "앞 결과가 필요하면 $x = … 로 받아 인자로 넘깁니다.")
    return f"`{receiver}` 자리는 파이프와 명시 인자 가운데 하나로만 채우세요."


def rejection_message(prefix, issues):
    """거절 봉투의 error 는 스스로 설명한다 — 문자열만 읽는 소비자(알림·이력·예약 결과·
    중첩 실행의 바깥)가 많다 (71회차 B71-3). 첫 진단과 남은 수."""
    if not issues:
        return prefix
    first = issues[0]
    more = f" 외 {len(issues) - 1}건" if len(issues) > 1 else ""
    return f"{prefix}: {first.get('message', '')} ({first.get('code', '')}){more}"


def finish_diagnostics(compiler):
    # 함수 정의와 그 호출을 각각 검사하면 같은 자리의 같은 오류가 호출 경로만 달리 두 번 쌓인다(긴문장 L9-3).
    seen, unique = set(), []
    for entry in compiler.issues:
        where = entry.get('source_span') or {}
        key = (entry.get('code'), entry.get('message'), where.get('start'), where.get('end'))
        if key not in seen:
            seen.add(key)
            unique.append(entry)
    compiler.issues[:] = unique
    for entries, severity in ((compiler.issues, 'error'), (compiler.guards, 'information')):
        for entry in entries:
            old = entry['source_span']
            node = Node('diagnostic', old['start'], old['end'])
            entry['source_span'] = span(compiler.source, node)
            entry['location'] = location(compiler.source, compiler.source_map, node)
            entry.setdefault('code', 'RUNTIME_GUARD')
            entry.setdefault('rule', entry['code'])
            entry.setdefault('severity', severity)
            entry.setdefault('message', f"실행 중 {entry.get('expected', '값')} 계약을 확인합니다."
                             if severity == 'information' else entry.get('expected', '계약 확인이 필요합니다.'))
            entry.setdefault('hint', HINTS.get(entry['code'], '해당 위치의 계약과 호출 인자를 확인하세요.'))
            if (entry['code'] == 'TYPE' and entry.get('expected') == 'List<Record>'
                    and str(entry.get('actual', '')).startswith('List<Result<')):
                entry['message'] = ('객체 행 목록 자리에 성공·실패 Result 목록을 넘겼습니다. '
                                    'table:each의 mode:"flat_map"에서 is_ok로 가르고 '
                                    '성공은 [unwrap($it)], 실패는 []를 반환한 뒤 연결하세요. '
                                    '실패 사유는 원래 결과에서 확인하세요.')
                entry['hint'] = ('on_error:"collect"의 결과는 성공·실패를 담은 Result 목록입니다. 각 원소를 is_ok($r)로 가르고 '
                                 'unwrap($r)·error_of($r)로 풀어 레코드 목록을 만든 뒤 넘기세요. 성공만 이을 때는 '
                                 'table:each mode:"flat_map" 안에서 성공이면 [unwrap($it)], 실패면 []를 반환합니다.')
            elif (entry['code'] == 'TYPE' and entry.get('expected') == 'List<Record>'
                    and str(entry.get('actual', '')).startswith('List<')):
                entry['hint'] = ('이 입력은 객체 행 목록을 요구합니다. zip/enumerate의 행은 목록입니다. '
                                 '각 원소를 table:each로 명시적 필드의 레코드로 변환하세요. '
                                 '원소를 그대로 거르는 일은 [table:filter]{where:($x)=>…}가 '
                                 '문자열·숫자 목록에도 합니다.')
            for frame in entry.get('call_path', []):
                for key in ('call', 'definition'):
                    if frame.get(key):
                        p = frame[key]
                        frame[key] = location(compiler.source, compiler.source_map,
                                              Node('frame', p['start'], p['end']))


def syntax_report(exc, source):
    diagnostic = exc.view(source)
    fallback = {'compile': '호출 인자·타입·해당 위치의 계약을 확인하세요.',
                'permission': '현재 주체와 프로젝트의 접근 권한 및 기록 범위를 확인하세요.',
                'protocol': '실행 기록과 요청 프로토콜을 확인하세요. 완료 여부가 불명확한 외부 작업은 반복하지 마세요.'}
    diagnostic.update(rule=exc.code, severity='error',
                      hint=HINTS.get(exc.code, fallback.get(exc.kind, '오류 원인과 실행 상태를 확인하세요.')))
    if exc.node:
        diagnostic['location'] = location(source, [{'name': '<program>', 'start': 0, 'end': len(source)}], exc.node)
    return {'edition': 2, 'ok': False, 'success': False, 'executed': False,
            'status': 'invalid' if exc.kind == 'compile' else 'failed',
            'error': str(exc), 'diagnostic': diagnostic,
            'issues': [diagnostic] if exc.kind == 'compile' else [],
            'guards': [], 'source_hash': digest(source)}


def project_context_warning(plan, project_path):
    """검사 단계의 문맥 사전경고(긴문장 32·33회차 L33-3).

    프로젝트 경로가 필요한 외부 액션을 쓰는데 요청에 프로젝트 문맥(body project_id·project_path·thread_context)이
    없으면 실행은 첫 호출에서 '활성 프로젝트 경로를 확보할 수 없어' 로 거절된다 — 검사가 통과한 뒤에.
    문장 인자 project_id 는 그 step 에만 적용되므로 거절하지 않고 경고로 남긴다."""
    actions = (plan.preflight or {}).get('actions') or []
    if not actions:
        return None
    needing = []
    try:
        for key in actions:
            spec = plan.registry.get(key)
            effects = set((spec.contract if spec else {}).get('effects') or [])
            if not effects & {'read_external', 'write_external', 'unknown'}:
                continue
            node, _, action = key.partition(':')
            config = (_installed_nodes().get(node) or {}).get('actions', {}).get(action) or {}
            if config.get('scope', 'project') in ('workspace', 'system'):
                continue
            needing.append(key)
        if not needing:
            return None
        import contextlib
        import io
        from ibl_routing import resolve_project_path
        with contextlib.redirect_stdout(io.StringIO()):  # 안전망 WARN 출력은 검사 응답이 아니다
            if resolve_project_path(project_path, {}):
                return None
    except Exception:
        return None  # 사전경고는 검사를 막지 않는다
    return {'code': 'PROJECT_CONTEXT', 'severity': 'warning',
            'message': '요청에 프로젝트 문맥이 없습니다. 프로젝트 경로가 필요한 액션은 실행이 첫 호출에서 거절됩니다: '
                       + ', '.join(needing),
            'actions': needing,
            'hint': '/ibl/execute 요청 body 에 project_id 를 넣으세요(each·병렬 가지까지 전파). '
                    '문장 인자 project_id 는 그 step 에만 적용됩니다.'}


def _installed_nodes():
    try:
        from ibl_registry import load_nodes_installed
        return load_nodes_installed().get('nodes', {}) or {}
    except Exception:
        return {}


def compact_check(plan):
    """Keep error diagnostics inline and preserve information guards for inspection."""
    import json
    from supervision_store import current_evidence_store
    from result_read_contract import DEFAULT_LIMIT

    report = plan.report()
    report['execution_note'] = '검사만 수행했습니다. 도구 실행·파일 생성은 하지 않았습니다.'
    report['next_action'] = ('진단 위치를 수정한 뒤 다시 검사하세요.' if plan.issues else
                             '실행하려면 같은 code·inputs·budget으로 check를 제거하거나 false로 호출하세요. '
                             '실행 결과의 success·executed와 쓰기 영수증을 확인한 뒤 산출물을 읽으세요.')
    if not plan.guards:
        return report
    useful = [g for g in plan.guards
              if g.get('expected') != 'Unknown' or g.get('actual') != 'Unknown']
    try:
        ref = current_evidence_store().evidence(json.dumps({'guards': plan.guards}, ensure_ascii=False))
    except (OSError, ValueError, TypeError):
        report.update(guards=plan.guards, guards_omitted=0)
        return report
    report.update(guards=[], guards_omitted=len(plan.guards),
                  runtime_checks={'total': len(plan.guards), 'informative': len(useful)},
                  guards_ref={'id': ref['id'], 'chars': ref['chars'],
                              'read_args': {'id': ref['id'], 'path': ['guards'],
                                            'offset': 0, 'limit': DEFAULT_LIMIT}})
    return report


def numeric_operand(compiler, node, typ):
    """Use exactly the runtime number observation for literal operands."""
    if typ.kind == 'Never':
        return
    if node.kind == 'literal':
        try:
            number(node.data['value'])
        except Fault as exc:
            compiler.issue(node, exc.code, str(exc), expected='Number', actual=str(typ))
        return
    if typ.kind == 'Union':
        for member in alternatives(typ):
            numeric_operand(compiler, node, member)
    elif typ.kind in ('Text', 'Unknown'):
        compiler.need(node, typ if typ.kind == 'Unknown' else UNKNOWN, NUMBER)
    elif typ.kind != 'Number':
        advice = {}
        if typ.kind == 'Null' and node.kind == 'pure_call' and node.data['fn'].data.get('name') == 'find':
            advice['hint'] = ('find(글, 찾을것)은 못 찾으면 null입니다. 파이썬처럼 못 찾으면 -1인 수를 받으려면 '
                              '$글.find(찾을것)으로 쓰세요. null을 직접 가르려면 $i == null ? 기본값 : $i + 1.')
        elif typ.kind == 'Null':
            advice['hint'] = (
                'null일 수 있는 피연산자는 같은 값을 직접 검사해 분기하세요: '
                '$값 == null ? null : $값 * 2. 별도 상태 변수의 문자열 판정은 '
                '원래 필드의 non-null 조건으로 연결해 추론하지 않습니다. '
                'null 처리 결과는 과제 기준으로 정하세요.')
        if typ.kind == 'List':
            advice['hint'] = ('목록은 수가 아닙니다. 되풀이는 $목록 * 3, 잇기는 $a + $b, '
                              '펴기는 [y for 행 in $목록 for y in 행]입니다.')
        compiler.issue(node, 'ARITHMETIC', f'산술로 관측할 수 없는 타입: {typ}',
                       expected='Number', actual=str(typ), **advice)


def access_type(compiler, node, base, key, key_type=None):
    """Check each possible receiver shape, retaining its projected type."""
    if base.kind == 'Never':
        return base
    if base.kind == 'Union':
        values = [access_type(compiler, node, member, key, key_type)
                  for member in alternatives(base)]
        result = values[0]
        for value in values[1:]:
            result = join(result, value)
        return result
    from common.expression_methods import method_hint
    from common.expression_modules import date_field_hint, other_module
    from ibl_v2_types import select_type
    if base.kind == 'Thing':
        base = Type('Record', tuple((k, TEXT) for k in ('kind', 'id', 'label')), open=False)
    if base.roles is not None:
        if isinstance(key, str):
            from ibl_v2_nouns import access
            projected = access(compiler, node, base, key)
            if projected is not None:
                return projected
        elif key_type is not None and key_type.kind == 'Number':
            base = dict(base.fields)['items']       # `$묶음[0]` 은 그 묶음의 첫 사물이다.
    if base.kind == 'Record' and isinstance(key, str):
        fields = dict(base.fields)
        if key in fields:
            return select_type(base, key)[0]
        if not base.open:
            available = ', '.join(list(fields)[:24])
            from common.expression_methods import METHODS
            told = method_hint(key) or (f'메서드를 값으로 넘기지 않습니다. lambda k: $레코드.{key}(k)처럼 쓰세요.'
                                        if key in METHODS else None)
            compiler.issue(node, 'MISSING_FIELD',
                           f'선언된 필드가 없습니다: {key}. 선택 필드는 has/get을 쓰세요.'
                           + (f' 사용 가능한 필드: {available}' if available else ''),
                           **({'hint': told} if told else {}))
        else:
            if base.observed:
                observed = [k for k, _ in base.fields]
                compiler.warn(node, 'UNOBSERVED_FIELD',
                              f'관측된 반환 필드에 없는 이름입니다: {key}. 관측 필드: {", ".join(observed)}',
                              field=key, observed=observed)
            compiler.need(node, UNKNOWN, UNKNOWN)
        return UNKNOWN
    if (base.kind == 'Record' and node.kind == 'index' and not base.open and dict(base.fields).keys() == MATCH_FIELDS
            and (type(key) is int or (key is None and key_type is not None and key_type.kind == 'Number'))):
        return join(TEXT, NULL)      # 정규식이 맞은 자리의 `$m[1]` = `$m.group(1)`(2026-12-23 언어 개정)
    if base.kind == 'Record' and key is None and node.kind == 'index':
        compiler.need(node, key_type, TEXT)
        selected, missing = select_type(base, key_type)
        if missing:
            compiler.need(node, UNKNOWN, UNKNOWN)
        return selected
    if base.kind in ('List', 'Text') and node.kind == 'index':
        compiler.need(node, key_type, NUMBER)
        if (base.kind == 'List' and base.positions is not None
                and type(key) is int and -len(base.positions) <= key < len(base.positions)):
            return select_type(base, key)[0]
        return base.item if base.kind == 'List' else TEXT
    if base.kind == 'Unknown':
        from ibl_v2_requirements import project
        compiler.need(node, base, Type('Record') if node.kind == 'field' else UNKNOWN)
        return project(base, key)
    else:
        hint = HINTS['FIELD_TYPE']
        if base.kind == 'Record' and 'items' in dict(base.fields):
            hint = '반환값은 items 행 목록을 가진 Record입니다. 값.items[0]처럼 목록 필드를 먼저 선택하세요.'
        elif base.kind == 'Result':
            hint = ('반환값은 Result입니다. is_ok(값)으로 성공을 확인하고 unwrap(값)으로 값을 꺼내세요. '
                    '실패는 error_of(값)으로 읽습니다. .value는 전송 JSON 표시이며 IBL 필드가 아닙니다.')
        elif base.kind == 'Callable' and (other := other_module(node.data['base'])):
            hint = other
        elif node.kind == 'field' and (method := method_hint(key)):
            hint = method
        elif base.kind == 'Callable' and node.data['base'].kind == 'builtin':
            hint = ('형 이름에 딸린 함수(str.upper, dict.get)는 없습니다. lambda x: x.upper()처럼 쓰세요.')
        elif base.kind == 'Text' and node.kind == 'field' and (dated := date_field_hint(key)):
            hint = dated
        elif node.kind == 'field' and (method := method_hint(key)):
            hint = method
        elif base.kind == 'List':
            hint = ('반환값은 List입니다. .items/.value를 붙이지 말고 값[0]처럼 직접 인덱싱하세요. '
                    '표 연산·each 에는 목록이든 {items:[…]} 봉투든 그대로 넘기면 됩니다.')
        compiler.issue(node, 'FIELD_TYPE', f'{base}에 해당 필드 접근을 할 수 없습니다.', hint=hint)
    return UNKNOWN


def row_flow_type(compiler, node, contract, args, fields, values, result, env, names, readonly):
    """Preserve row observations using the vocabulary's existing flow contract."""
    flow = contract.get('analysis', {}).get('flow', {})
    from ibl_v2_types import rows_type
    source = rows_type(args.get(contract.get('pipe_input'), UNKNOWN))
    schema_param = flow.get('schema_param') or contract.get('analysis', {}).get('schema_param')
    if schema_param:
        from common.record_schema import schema_fields, schema_types
        from ibl_callable_contract import UNRESOLVED
        inspect_param = contract.get('analysis', {}).get('ai_inspect_param')
        inspecting = values.get(inspect_param) if inspect_param else None
        if inspecting is not None:
            # Inspection returns the original rows, or is dynamic at runtime.
            if inspecting is not UNRESOLVED and source.kind == 'List':
                return Type('Record', fields=(('items', source),), open=True)
            return result
        try:
            columns = schema_fields(values.get(schema_param))
            scalar_types = schema_types(values.get(schema_param))
            from common.record_schema import hidden_schema_fields, hidden_schema_message
            input_param = contract.get('analysis', {}).get('schema_input_fields_param')
            known_fields = set()
            for variant in alternatives(source):
                if variant.kind == 'List':
                    for row_variant in alternatives(variant.item):
                        known_fields.update(dict(row_variant.fields))
            collisions = hidden_schema_fields(values.get(schema_param), values.get(input_param), known_fields)
            if collisions:
                compiler.issue(node, 'ARGUMENT_CONTRACT', hidden_schema_message(collisions))
        except ValueError as exc:
            compiler.issue(node, 'ARGUMENT_CONTRACT', str(exc))
            return result
        projection = values.get(flow.get('columns_param'))
        if columns or isinstance(projection, list) and projection:
            # Explicit scalar labels share the runtime schema guard. Extraction
            # can still return null; prose and overwritten input types stay Unknown.
            # 입력 행의 칸은 결과 행에 그대로 남는다(실행 계약). 입력 행 모양이 하나의 닫힌 Record 로
            # 확정될 때만 결과 행을 닫는다 — 모양이 갈리거나(여러 반환 경로) 모르는 입력이면 열어 둔다.
            # 행을 받지 않는 추출(글에서 행을 만드는 self:struct)은 schema 칸이 전부라 닫는다.
            # 닫아 버리면 실행에서는 있는 입력 칸(id 등)을 읽는 식이 MISSING_FIELD 로 거절된다(긴문장 53회차 L53-6).
            lists = list(alternatives(source))
            row_shapes = [shape for variant in lists if variant.kind == 'List' and variant.item is not None
                          for shape in alternatives(variant.item)]
            known = {key: None for shape in row_shapes if shape.kind == 'Record' for key, _ in shape.fields}
            exact_input = (all(variant.kind == 'List' for variant in lists) and len(row_shapes) == 1
                           and row_shapes[0].kind == 'Record' and not row_shapes[0].open)
            projected_keys = isinstance(projection, list) and bool(projection)
            keys = list(projection) if projected_keys else list(dict.fromkeys([*known, *(columns or [])]))
            if all(isinstance(k, str) for k in keys):
                from ibl_v2_types import NULL, declared
                row = Type('Record', fields=tuple(
                    (k, join(declared(scalar_types[k]), NULL) if k in scalar_types else UNKNOWN)
                    for k in keys), open=flow.get('accepts') == 'items' and not (projected_keys or exact_input))
                return Type('Record', fields=tuple({**dict(result.fields), 'items': Type('List', item=row)}.items()), open=True)
    if source.kind != 'List' or flow.get('accepts') != 'items':
        return result
    row = source.item or UNKNOWN
    projected = None
    checked = set(flow.get('reads_fields', []))
    if flow.get('columns_param'):
        checked.add(flow['columns_param'])
    for param in sorted(checked):
        field = fields.get(param)
        if field is None:
            continue
        if any(t.kind == 'Callable' for t in alternatives(args.get(param, UNKNOWN))):
            value = compiler.apply_callable(field, args[param], [row],
                                            [field], env, names, readonly, require_pure=True)
            if param in flow.get('row_condition_params', []):
                compiler.need(field, value, Type('Bool'))
            if param == flow.get('columns_param'):
                projected = value
        elif param not in flow.get('row_condition_params', []):
            value = values.get(param)
            columns = [value] if isinstance(value, str) else value if isinstance(value, list) else []
            selected = []
            for name in columns:
                if isinstance(name, str):
                    # Flow observations are advisory. Sparse/declared input rows
                    # keep the tool's runtime field checks (and catch/?? recovery).
                    current = (access_type(compiler, field, row, name) if row.observed
                               else dict(row.fields).get(name, UNKNOWN) if row.kind == 'Record'
                               else UNKNOWN)
                    selected.append((name, current))
            if flow.get('columns') == 'subset' and selected:
                projected = Type('Record', fields=tuple(selected), open=False)
    mode = flow.get('columns')
    if mode == 'keep':
        output = row
        for param in flow.get('row_condition_params', []):
            narrowed = kept_rows(compiler, args.get(param, UNKNOWN), row)
            if narrowed is not None:
                output = narrowed
                break
    elif mode == 'subset' and projected and projected.kind == 'Record':
        output = projected
    elif mode == 'add' and projected and projected.kind == 'Record' and row.kind == 'Record':
        output = Type('Record', fields=tuple({**dict(row.fields), **dict(projected.fields)}.items()),
                      open=row.open, observed=row.observed)
    else:
        return result
    rows = Type('List', item=output)
    if result.kind == 'List':
        return rows
    if result.kind == 'Record' and flow.get('emits') == 'items':
        return Type('Record', fields=tuple({**dict(result.fields), 'items': rows}.items()),
                    open=result.open, observed=result.observed)
    return result


def json_argument(compiler, node, typ):
    """Check known structural exclusions; leave unknown values to strict JSON at runtime.

    This is not a second serializer: numeric precision and text contents remain
    owned by public_result. Walk each shared type once, with bounded diagnostics.
    """
    pending, seen, uncertain = [(typ, '$')], set(), False
    while pending and len(seen) < 4096:
        current, path = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if current.kind in ('Unit', 'Callable', 'Result', 'ForeignRef'):
            compiler.issue(
                node, 'NON_JSON_RESULT', f'json()의 {path}에 있는 {current.kind}는 JSON 값이 아닙니다.',
                actual=current.kind,
                details={'reason': 'unsupported_type', 'path': path, 'value_type': current.kind},
                hint=RESULT_JSON_HINT if current.kind == 'Result' else JSON_RUNTIME_HINTS['unsupported_type'])
            return
        if current.kind == 'Union':
            pending.extend((member, path) for member in current.item)
        elif current.kind == 'List':
            children = ([(child, f'{path}[{i}]') for i, child in enumerate(current.positions)]
                        if current.positions is not None else [(current.item or UNKNOWN, path + '[*]')])
            pending.extend(children)
        elif current.kind == 'Record':
            uncertain |= current.open or current.observed
            if not current.observed:
                pending.extend((child, (path + '.' + key)[:256]) for key, child in current.fields)
        elif current.kind == 'Unknown':
            uncertain = True
    if uncertain or pending:
        guard = {'source_span': span(compiler.source, node),
                 'expected': 'json()의 미확정 값은 실행 시 JSON 표현 가능성을 확인합니다.',
                 'actual': str(typ), 'call_path': list(compiler.call_path)}
        if guard not in compiler.guards:
            compiler.guards.append(guard)


def kept_rows(compiler, callback, row):
    """조건을 지난 행의 형 — `x != null` 로 거른 뒤의 x 는 null 이 아니다. 조건이 그 자리에 적은 함수가 아니면 None."""
    from ibl_v2_narrow import narrow
    from ibl_v2_types import NEVER
    candidates = list(alternatives(callback))
    if not candidates or not all(t.kind == 'Callable' and t.item and t.item[0] == 'lambda' for t in candidates):
        return None
    narrowed = NEVER
    for candidate in candidates:
        predicate = compiler.lambda_nodes[candidate.item[1]]
        if len(predicate.data['params']) != 1:
            return row
        name = predicate.data['params'][0]
        narrowed = join(narrowed, narrow({name: row}, predicate.data['body'])[name])
    return narrowed


def method_target(fn, types, nodes):
    """`$r.이름(…)` — 레코드의 그 칸이 함수로 알려져 있으면 메서드가 아니라 그 함수다(실행기와 같은 규칙)."""
    if fn.kind == 'Callable' and fn.item and fn.item[0] == 'builtin' and fn.item[1][:1] == '.' \
            and types and types[0].kind == 'Record':
        held = dict(types[0].fields).get(fn.item[1][1:])
        if held is not None and held.kind == 'Callable':
            return held, types[1:], nodes[1:]
    return fn, types, nodes


def builtin_type(compiler, node, name, types, env=None, names=None, readonly=None):
    """Structural obligations only; never invoke a callback or external tool."""
    from common.expression_functions import CONTRACTS
    from common.expression_methods import SAME, CONTRACTS as PYTHON, result_type
    name = SAME.get(name, name)
    from ibl_v2_types import declared
    if name in ('thing', 'every', 'atleast', 'none', 'through', 'why'):
        from ibl_v2_nouns import builtin_type as noun_builtin
        return noun_builtin(compiler, node, name, types)
    if name in ('union', 'intersection', 'difference'):
        from ibl_v2_nouns import set_type
        sets = set_type(compiler, node, name, types)
        if sets is not None:
            return sets
    # 목록을 읽는 함수에 들어온 명사값은 그 행이다.
    if name not in ('has', 'get', 'json', 'evidence', 'keys', 'values', 'entries'):
        from ibl_v2_types import listed
        types = [listed(t) for t in types]
    if name == 'contains' and len(types) == 2 and types[0].kind in ('List', 'Unknown'):
        return declared('Bool')      # contains(목록, 값) = 값 in 목록. 형을 모르면 실행이 가른다.
    if name in CONTRACTS:
        spec = CONTRACTS[name]
        # join 은 두 인자의 순서를 묻지 않는다 — 첫 인자가 목록이거나, 둘째만 Text 로 확정이면 (목록, 구분자)로 읽는다.
        swapped = (name == 'join' and len(types) == 2
                   and (types[0].kind == 'List' or (types[1].kind == 'Text' and types[0].kind != 'Text')))
        for i, typ in enumerate(types):
            expected = spec[2][1 - i if swapped else min(i, len(spec[2]) - 1)]
            before = len(compiler.issues)
            compiler.need(node.data['args'][i], typ, declared(expected))
            for issue in compiler.issues[before:]:
                issue['hint'] = f"{name}({', '.join(spec[2])})의 인자 순서를 확인하세요. {i + 1}번째는 {expected}입니다."
                if 'Null' in str(typ) and 'Null' not in expected:
                    issue['hint'] = ('없을 수 있는 값입니다(정규식의 묶음·get의 결과 등). coalesce($값, 기본값)으로 채우거나 '
                                     '$값 != null 인지 먼저 물으세요.')
                if name == 'contains' and i == 0 and typ.kind == 'List':
                    issue['hint'] = 'contains(목록, 값)에는 exact를 쓰지 않습니다. 목록은 값이 같은지로 찾습니다: $찾는값 in $목록'
                elif name == 'join':
                    issue['hint'] = ('join은 구분자(Text)와 문자열 목록을 받습니다(순서는 어느 쪽이든). '
                                     '예: join(", ", ["가", "나"]). 목록의 원소는 Text여야 하니 '
                                     '숫자·레코드는 each에서 text()나 필드로 바꾼 뒤 합치세요. '
                                     'each 결과를 $rows에 받은 뒤 join("\\n", $rows)로 합치세요. '
                                     '$it는 each 본문 안에서만 정의됩니다.')
        result = declared(spec[3])
        if name in PYTHON:
            return result_type(compiler, node, name, types, result, lambda at, fn, given: compiler.apply_callable(
                at, fn, given, [at] * len(given), env, names, readonly, require_pure=True))
        if name in ('map', 'filter') and types and types[0].kind == 'List':
            item = types[0].item or UNKNOWN
            callback = node.data['args'][1]
            # 행마다 모양이 다르면 모양마다 적용한다 — `$o.f($o)` 는 자기 모양의 f 에 자기를 넣는다.
            from ibl_v2_types import NEVER
            mapped = NEVER
            for shape in alternatives(item):
                mapped = join(mapped, compiler.apply_callable(callback, types[1], [shape], [callback], env, names,
                                                              readonly, require_pure=True))
            if name == 'filter':
                compiler.need(callback, mapped, BOOL)
                kept = kept_rows(compiler, types[1], item)
                return Type('List', item=item if kept is None else kept)
            return Type('List', item=mapped)
        if name == 'sorted' and types and types[0].kind == 'List':
            key_type = types[0].item or UNKNOWN
            key_node = node.data['args'][0]
            if len(types) > 1:
                key_node = node.data['args'][1]
                if any(t.kind == 'Callable' for t in alternatives(types[1])):
                    key_type = compiler.apply_callable(key_node, types[1], [key_type], [key_node], env, names, readonly, require_pure=True)
                elif key_node.kind == 'literal' and isinstance(key_node.data['value'], str):
                    # Field-name sorting uses the table's heterogeneous buckets,
                    # including textual fallback for structures and booleans.
                    key_type = UNKNOWN
                elif types[1].kind != 'Null':
                    key_type = UNKNOWN
            if _unordered(key_type):
                from common.expression_functions import _MULTI_KEY_HINT
                compiler.issue(key_node, 'UNORDERED', 'sorted의 키는 순서 비교 가능한 값이어야 합니다(수·글자·시각·사물, '
                                                      '그런 값의 묶음). ' + _MULTI_KEY_HINT)
        if name in ('unique', 'intersection', 'difference', 'sorted') and types and types[0].kind == 'List':
            return Type('List', item=types[0].item or UNKNOWN)
        if name == 'union' and types:
            result = types[0]
            for typ in types[1:]:
                result = join(result, typ)
        return result
    nodes = node.data['args']
    def need(i, typ):
        if i < len(types):
            compiler.need(nodes[i], types[i], typ)
    if name == 'len':
        need(0, join(join(TEXT, Type('List', item=UNKNOWN)), Type('Record')))
        if types and any(t.kind == 'Record' for t in alternatives(types[0])):
            compiler.warn(node, 'RECORD_LENGTH',
                          'Record에 적용한 len은 내부 목록의 행 수가 아니라 필드 수를 셉니다.')
        return NUMBER
    if name in ('has', 'get'):
        need(0, Type('Record'))
        need(1, TEXT)
        if name == 'has':
            return BOOL
        from ibl_v2_types import select_type, NULL
        if len(types) == 2 and types[0].kind == 'Unknown' and types[1].literal is not None:
            from ibl_v2_requirements import project
            return project(types[0], types[1].literal)
        return select_type(types[0], types[1], types[2] if len(types) > 2 else NULL)[0]
    if name in ('number', 'abs', 'round'):
        if name == 'number' and len(types) == 2:
            # Invalid input is an ordinary fallback value only in this explicit form.
            return join(NUMBER, types[1])
        if types:
            numeric_operand(compiler, nodes[0], types[0])
        if name == 'round':
            need(1, NUMBER)
        return NUMBER
    if name == 'isinstance':
        return BOOL
    if name == 'coalesce':
        # 마지막 인자가 기본값이다 — 앞 인자들의 null 은 결과에 남지 않는다.
        from ibl_v2_types import NEVER
        result = types[-1] if types else NULL
        for typ in types[:-1]:
            for member in alternatives(typ):
                if member.kind != 'Null' and member != NEVER:
                    result = join(result, member)
        return result
    if name == 'propagate':
        if types and types[0].kind == 'Record':
            from ibl_v2_types import NEVER
            return NEVER
        need(0, Type('Result', item=UNKNOWN))
        return types[0].item or UNKNOWN if types and types[0].kind == 'Result' else UNKNOWN
    if name in ('is_ok', 'unwrap', 'error_of'):
        need(0, Type('Result', item=UNKNOWN))
        if name == 'is_ok':
            return BOOL
        if name != 'unwrap' or not types:
            return UNKNOWN
        # Union.item is a tuple of types, whereas Result.item is one type.
        # Invalid operands already have a diagnostic; never propagate that tuple.
        members = list(alternatives(types[0]))
        if any(t.kind != 'Result' for t in members):
            return UNKNOWN
        result = members[0].item or UNKNOWN
        for member in members[1:]:
            result = join(result, member.item or UNKNOWN)
        return result
    if name == 'reduce':
        need(0, Type('List', item=UNKNOWN))
        need(2, Type('Callable'))
        if len(types) == 3:
            item = types[0].item if types[0].kind == 'List' else UNKNOWN
            # A fixed point keeps accumulator changes conservative, with bounded work.
            accumulator = types[1]
            for _ in range(4):
                returned = compiler.apply_callable(nodes[2], types[2], [accumulator, item or UNKNOWN],
                                                   [nodes[1], nodes[0]], env, names, readonly, require_pure=True)
                widened = join(accumulator, returned)
                if widened == accumulator:
                    return accumulator
                accumulator = widened
            compiler.need(node, UNKNOWN, UNKNOWN)
        return UNKNOWN
    if name == 'text':
        before = len(compiler.issues)
        need(0, join(join(TEXT, NUMBER), BOOL))
        for issue in compiler.issues[before:]:
            kinds = {member.kind for member in alternatives(types[0])}
            if kinds & {'List', 'Record'}:
                issue['hint'] = ('목록·레코드를 글자로 만드는 것은 json($값)입니다. 한 필드만이면 필드를 고르세요'
                                 '(오류 값은 $error.message).')
            elif 'Null' in kinds:
                issue['hint'] = "null일 수 있는 값은 기본값을 정해 넘기세요: str(coalesce($값, '-'))"
        # 컴파일 시 값이 정해진 글자·정수는 글자 리터럴로 전달한다 — 자원 정체(가지별 경로)의 재료(100회차 L100-2).
        if types and types[0].kind == 'Text' and isinstance(types[0].literal, str):
            return Type('Text', literal=types[0].literal)
        if types and types[0].kind == 'Number' and type(types[0].literal) is int:
            return Type('Text', literal=str(types[0].literal))
        return TEXT
    if name == 'json':
        if types:
            json_argument(compiler, nodes[0], types[0])
        return TEXT
    if name == 'evidence':
        return Type('Record')
    return UNKNOWN


def assigned_names(node):
    """Potential mutations in a repeat frame, excluding nested value frames."""
    result = set()
    def visit(value):
        if isinstance(value, Node):
            if value.kind in ('def', 'lambda', 'parallel', 'fallback', 'suppose'):
                return
            if value.kind == 'call':
                return
            if value.kind == 'bind':
                result.add(value.data['name'])
            for child in value.data.values():
                visit(child)
        elif isinstance(value, dict):
            for child in value.values():
                visit(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                visit(child)
    visit(node)
    return result


def similar_names(name, candidates, limit=3):
    """받지 않는 이름 대신 권할 이름 — 왜 비슷한지 말할 수 있는 것만.

    글자 거리만으로 고르면 뜻이 다른 인자를 권한다(실행 기록 2026-12-05: `command`→`format`, `device`→`elevate`,
    `end_year`→`indicator`, `start`→`target` — 권고 41꼴 가운데 절반). 권고는 실행자가 그대로 따르므로 틀린 권고는
    없는 것보다 나쁘다. 남기는 것은 셋: 오타(거의 같은 글자), 이름 조각의 포함(`start`→`start_date`,
    `task_ref`→`ref`), 줄임(`command`→`cmd`, `mapping`→`map`). 나머지는 이어지는 전체 인자 목록에서 뜻으로 고른다.
    """
    import re
    from difflib import SequenceMatcher

    def tokens(text):
        return {part for part in re.split(r"[_\W]+", text.lower()) if part}

    def abbreviates(short, long):
        if len(short) < 3 or len(short) >= len(long) or short[0] != long[0]:
            return False
        rest = iter(long)
        return all(ch in rest for ch in short)

    target, parts = name.lower(), tokens(name)
    scored = []
    for candidate in candidates:
        other = candidate.lower()
        ratio = SequenceMatcher(None, target, other).ratio()
        pieces = tokens(candidate)
        contained = bool(parts and pieces) and (parts <= pieces or pieces <= parts)
        if ratio >= 0.8 or contained or abbreviates(other, target) or abbreviates(target, other):
            scored.append((ratio, candidate))
    return [candidate for _ratio, candidate in sorted(scored, key=lambda item: (-item[0], item[1]))[:limit]]


def task_result_type(schema, args, result):
    """Carry the result type on the receipt Record, without adding a wire field."""
    from ibl_v2_types import static_value, NULL
    if result.kind != 'Record':
        return result
    fields = dict(result.fields)
    if schema == 'human_input':
        declarations = args.get('fields', UNKNOWN).positions
        if not declarations:
            return result
        answer = {'answered_by': TEXT, 'answered_at': TEXT}
        for declaration in declarations:
            spec = dict(declaration.fields)
            key = static_value(spec.get('key'))
            if not isinstance(key, str):
                return result
            kind = static_value(spec.get('type')) if 'type' in spec else 'text'
            typ = BOOL if kind == 'toggle' else TEXT if kind else UNKNOWN
            if kind in ('images', 'files'):
                typ = Type('List', item=TEXT)
            elif kind == 'select':
                options = spec.get('options', UNKNOWN).item
                typ = dict(options.fields).get('value', UNKNOWN) if isinstance(options, Type) else UNKNOWN
                if static_value(spec.get('multiple')) is True:
                    typ = Type('List', item=typ)
            answer[key] = typ if static_value(spec.get('required')) is True else join(typ, NULL)
        fields['task_ref'] = Type('Record', item=Type('Record', tuple(answer.items()), open=False))
    elif schema == 'observe' and 'result' in fields:
        ref = args.get('ref', UNKNOWN)
        ref = dict(ref.fields).get('task_ref', ref)
        if ref.kind != 'Record' or not isinstance(ref.item, Type):
            return result
        waiting = static_value(args.get('op')) == 'wait' and static_value(args.get('suspend')) is True
        fields['result'] = ref.item if waiting else join(ref.item, NULL)
    return Type('Record', tuple(fields.items()), open=result.open)
