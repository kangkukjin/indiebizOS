"""Edition 2 pure operations; numeric observations belong to value_semantics."""
from dataclasses import dataclass
from decimal import Decimal
import json
import operator
import re
from common.value_semantics import (values_equal, compare_order,
                                    order_matches, list_membership, public_result,
                                    normalized_text, arithmetic_numbers)
from common.expression_functions import CONTRACTS, call as value_call
from common.expression_ir import Fault, Node, ResultValue, Unit, projection
from common.expression_things import NounValue, Quantifier, Thing


# (minimum, maximum) argument counts; shared by compiler and evaluator.
BUILTINS = {"len": (1, 1), "has": (2, 2), "get": (2, 3), "json": (1, 1),
            "number": (1, 2), "text": (1, 1), "abs": (1, 1), "round": (1, 2),
            "min": (1, 1000), "max": (1, 1000), "sum": (1, 1),
            "is_ok": (1, 1), "unwrap": (1, 1), "error_of": (1, 1), "propagate": (1, 1),
            "evidence": (1, 1), "reduce": (3, 3),
            # null 이 아닌 첫 값(2026-12-23 언어 개정, 사용자 승인). `값 or 기본값`은 빈 값을 거짓으로 보는 꼴이라
            # 받지 않고, `??`는 실패에만 듣는다 — null 하나만 가르는 짧은 꼴이 없어 조건 값을 매번 길게 썼다.
            "coalesce": (2, 1000),
            # 값의 종류 묻기(2026-12-23 언어 개정, 사용자 승인) — 구문 해석이 둘째 인자를 "Record|List" 꼴로 바꿔 넘긴다.
            "isinstance": (2, 2)}

BUILTINS.update({name: spec[:2] for name, spec in CONTRACTS.items()})


# 값의 종류를 묻는 이름(2026-12-23 언어 개정, 사용자 승인). 숫자는 한 종류라 int·float 는 함께만 쓴다.
KINDS = {'dict': 'Record', 'list': 'List', 'str': 'Text', 'bool': 'Bool', 'int': 'Number', 'float': 'Number'}
KIND_NAMES = ('isinstance가 가르는 종류는 dict·list·str·bool·(int, float)입니다: isinstance($값, dict), '
              'isinstance($값, (list, dict)). null은 $값 == null로 묻습니다.')
ONE_NUMBER = '숫자는 한 종류입니다. 정수와 실수를 가르지 않고 isinstance($값, (int, float))로 묻습니다.'


def kinds_text(names):
    """종류 이름들 → 실행이 견주는 종류 글자("Record|List"). 구문 해석과, 값으로 넘긴 isinstance 가 함께 쓴다."""
    if not names or any(name not in KINDS for name in names):
        raise Fault("KIND", KIND_NAMES)
    if ('int' in names) != ('float' in names):
        raise Fault("KIND", ONE_NUMBER)
    return '|'.join(dict.fromkeys(KINDS[name] for name in names))


@dataclass(frozen=True)
class Closure:
    params: tuple
    body: object
    env: dict


@dataclass(frozen=True)
class CallableRef:
    """A host-owned definition reference, without permissions or live runtime."""
    node: str
    action: str
    symbol: str | None = None


@dataclass(frozen=True)
class Builtin:
    """An internal callable reference, never an ordinary JSON value."""
    name: str


def free_names(node, bound=frozenset()):
    """Lexical dependencies of a pure expression, including nested lambdas.

    Capturing the entire frame retains unrelated results/callables and makes
    subsequent request fingerprints depend on work the callback never reads.
    Inner parameters shadow outer names, but inner free names must still be
    available when the outer closure creates that inner closure.
    """
    if isinstance(node, Node):
        if node.kind == "ref":
            return {node.data["name"]} - bound
        if node.kind == "lambda":
            return free_names(node.data["body"], bound | set(node.data["params"]))
        return free_names(node.data, bound)
    if isinstance(node, dict):
        children = node.values()
    elif isinstance(node, (list, tuple)):
        children = node
    else:
        children = ()
    result = set()
    for child in children:
        result.update(free_names(child, bound))
    return result


# 다른 언어의 관용 이름 → 이 언어의 내장 함수. 가까운 철자(difflib)로는 못 잇는 짝만 적는다
# (count→len 을 모르는 모델이 BUILTIN 거절을 받고 같은 이름을 다시 쓰던 자리 — 76회차 T24·F72-2 재확인).
_BUILTIN_SYNONYMS = {"count": "len", "length": "len", "size": "len", "string": "text",
                     "includes": "contains", "has_text": "contains",
                     "distinct": "unique", "sort": "sorted", "concat": "join", "lowercase": "lower",
                     "uppercase": "upper", "trim": "strip", "items": "entries",
                     "findall": "find_all", "matches": "find_all", "search": "find_all", "regex": "find_all",
                     "captures": "find_all", "index": "find", "index_of": "find", "indexof": "find",
                     "parse_json": "from_json", "json_parse": "from_json", "loads": "from_json",
                     "parse": "from_json"}


# 파이썬에는 있고 여기에는 없는 이름 — 대신 쓰는 꼴.
_PYTHON_ONLY = {
    "set": "집합은 없습니다. 겹침 없애기는 unique(목록), 합·교·차는 union·intersection·difference입니다.",
    "tuple": "튜플은 없습니다. 목록 [a, b]를 쓰세요.",
    "frozenset": "집합은 없습니다. 겹침 없애기는 unique(목록), 합·교·차는 union·intersection·difference입니다.",
    "divmod": "몫과 나머지는 [a // b, a % b]입니다.",
    "hex": 'f"{$수:x}"로 쓰세요.', "bin": 'f"{$수:b}"로 쓰세요.', "oct": 'f"{$수:o}"로 쓰세요.',
    "repr": "글자는 str($값), 구조는 json($값)으로 바꿉니다.", "slice": "조각은 $목록[1:3]으로 씁니다.",
    "ord": "글자의 번호는 다루지 않습니다. 글자끼리는 \"a\" < \"b\"처럼 바로 견줍니다(번호가 꼭 필요하면 등록 스크립트 글도구의 op:\"ord\").",
    "chr": "번호로 글자를 만들지 않습니다. 글자를 그대로 쓰세요(번호가 꼭 필요하면 등록 스크립트 글도구의 op:\"chr\").",
    "bool": "참거짓은 물어서 만듭니다: len($목록) > 0, $값 != null.",
    "print": "보일 값은 return으로 돌려주세요.", "open": "파일은 [self:read]·[self:write]가 맡습니다.",
    "type": "값의 종류는 isinstance($값, dict)처럼 묻습니다(dict·list·str·bool·(int, float)).",
    "next": "첫 항목은 [x for x in $목록 if 조건][0]입니다.", "iter": "목록을 그대로 쓰세요.",
    "input": "바깥 값은 inputs로 받습니다.", "eval": "식을 그대로 쓰세요.",
}


def unknown_builtin_message(name):
    """알 수 없는 내장 함수 이름의 진단 문장 — 컴파일·실행 두 자리가 같은 문장을 쓴다."""
    from difflib import get_close_matches
    if name in _PYTHON_ONLY:
        return f"알 수 없는 내장 함수: {name}. {_PYTHON_ONLY[name]}"
    from common.expression_modules import MODULES, OTHER_MODULES, home
    if name in OTHER_MODULES:
        return f"알 수 없는 이름: {name}. {OTHER_MODULES[name]}"
    if name in MODULES:
        return f"{name}은(는) 계산 모음입니다. {name}.이름(…)으로 부르세요."
    if home(name) and name not in _BUILTIN_SYNONYMS:
        return f"알 수 없는 내장 함수: {name}. {home(name)}(…)으로 쓰세요."
    from common.expression_methods import METHODS
    if name in METHODS and name not in _BUILTIN_SYNONYMS:      # 함수 꼴로 부른 메서드 — startswith($글, "x")
        return f"알 수 없는 내장 함수: {name}. {name}은(는) 값 뒤에 붙여 부릅니다: $값.{name}(…)"
    if name == "matches":
        return ("알 수 없는 내장 함수: matches. 정규식에 맞는지는 re.search(패턴, $글) != null, "
                "맞은 조각 전부는 find_all($글, 패턴)입니다.")
    import sys
    if name in sys.stdlib_module_names and name not in _BUILTIN_SYNONYMS:
        # 파이썬 모듈 이름에 비슷한 내장 함수(hashlib → has)를 권하면 길을 잃는다.
        return (f"알 수 없는 이름: {name}. 식의 계산 모음은 {'·'.join(sorted(MODULES))}뿐입니다. 다른 파이썬 모듈의 함수는 "
                f'[self:script]{{id:"python_libraries",args:{{op:"call",target:"{name}:함수이름",args:[인자]}}}}로 부르고, '
                '셸·파이썬 습관별 IBL 꼴은 read_guide(query="shell_to_ibl.md")에 있습니다.')
    near = [_BUILTIN_SYNONYMS[name]] if name in _BUILTIN_SYNONYMS else []
    near += [c for c in get_close_matches(name, BUILTINS, n=3, cutoff=0.6)
             if c not in near and "." not in c]
    return f"알 수 없는 내장 함수: {name}" + (f". 비슷한 내장 함수: {', '.join(near)}" if near else "")


def check_arity(name, count):
    if name not in BUILTINS:
        raise Fault("BUILTIN", unknown_builtin_message(name))
    lower, upper = BUILTINS[name]
    if not lower <= count <= upper:
        raise Fault("ARITY", f"{name}의 인자 수는 {lower}~{upper}개입니다.")


def boolean(value):
    if type(value) is not bool:
        raise Fault("BOOL_REQUIRED", "조건에는 Bool이 필요합니다. 빈 값은 거짓이 아닙니다 — "
                    "len($목록) == 0, $값 == null처럼 물으세요. `값 or 기본값`은 coalesce($값, 기본값)입니다.")
    return value


def _extreme(name, values, tick):
    """키 없는 min·max — 순서는 compare_order 한 곳(식의 <, sorted 와 같은 차례). 같으면 먼저 나온 값."""
    from common.expression_functions import _unordered_key_hint
    best = values[0]
    for value in values[1:]:
        tick()
        order = compare_order(value, best)
        if order is None:
            raise Fault("UNORDERED", f"{name}: 서로 비교할 수 없는 값입니다. " + _unordered_key_hint(value, best))
        if order < 0 if name == "min" else order > 0:
            best = value
    return best


def not_a_number_hint(value, op=None):
    """수가 아닌 값이 산술에 왔을 때 — 파이썬에서 그 자리에 쓰던 꼴의 대신을 말한다."""
    if isinstance(value, bool):
        return ("참거짓은 수가 아닙니다. 개수는 len([x for x in $목록 if 조건]), "
                "0·1로는 (1 if 조건 else 0)으로 쓰세요. ")
    if isinstance(value, list):
        return ("목록은 수가 아닙니다. 목록 펴기는 [y for 행 in $목록 for y in 행], "
                "되풀이는 $목록 * 3(횟수는 정수)입니다. ")
    if isinstance(value, str) and op in (None, "%") and re.search(r"%[-+0 #]*[\d.]*[sdifgxr]", value):
        return '글자 % 값 서식은 없습니다. f"{$값:.2f}"처럼 쓰세요. '
    if isinstance(value, str) and op == "*":
        return '변수에 든 글자는 곱하지 않습니다(숫자 글자일 수 있어서). 되풀이는 "".join([$글] * 3)으로 쓰세요. '
    return ""


def number(value):
    try:
        return arithmetic_numbers([value])[0]
    except ValueError as exc:
        preview = repr(value)[:240]
        raise Fault("NUMBER_REQUIRED", f"number(): 유한 숫자로 해석할 수 없습니다: {preview}. " + not_a_number_hint(value) +
                    "해석 실패는 오류입니다. number(value, null)로 실패값을 명시하거나 [try]/[catch]로 처리하세요.",
                    details={"operation": "number", "input_preview": preview,
                             "input_type": type(value).__name__, "expected": "finite number"}) from exc


def diagnostic_type(value):
    """진단용 IBL 값 타입 이름 — 파이썬 표현(Decimal·float)을 드러내지 않는다."""
    if isinstance(value, Thing):
        return f"사물<{value['kind']}>"
    if isinstance(value, NounValue):
        return "명사값"
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, (int, float, Decimal)):
        return "Number"
    return {str: "Text", list: "List", tuple: "List", dict: "Record", type(None): "Null"}.get(type(value), type(value).__name__)


def scalar_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    from common.value_semantics import integer_value
    integer = integer_value(value)
    if integer is not None:
        return str(integer)
    if isinstance(value, (str, int, float, Decimal)):
        return str(value)
    if isinstance(value, Thing):
        raise Fault("TEXT_REQUIRED", "사물은 글자가 아닙니다. 이름은 .label, 식별자는 .id로 읽으세요.",
                    details={"actual": "Thing", "ibl_type": "Thing", "expected": "Bool | Number | Text"})
    if value is None:
        raise Fault("TEXT_REQUIRED", "Text·Number·Bool만 문자열로 바꿀 수 있습니다. 이 값은 null입니다 — "
                    "보간·text() 앞에서 coalesce($x, '없음')처럼 기본값을 정하세요.",
                    details={"actual": "Null", "ibl_type": "Null", "expected": "Bool | Number | Text"})
    raise Fault("TEXT_REQUIRED", "Text·Number·Bool만 문자열로 바꿀 수 있습니다. 구조에는 json()을 쓰세요.",
                details={"actual": type(value).__name__, "ibl_type": diagnostic_type(value),
                         "expected": "Bool | Number | Text"})


def binary(op, left, right, *, legacy=False):
    if op in ("==", "!="):
        equal = values_equal(left, right)
        return equal if op == "==" else not equal
    if op in ("<", ">", "<=", ">="):
        result = compare_order(left, right)
        if result is None:
            from common.expression_functions import _unordered_key_hint
            raise Fault("UNORDERED", "서로 비교할 수 없는 값입니다. " + _unordered_key_hint(left, right))
        return order_matches(result, {"<": "lt", ">": "gt", "<=": "le", ">=": "ge"}[op])
    if op == "in":
        if isinstance(right, NounValue) and (right.bare or not right.rows):
            right = right.rows
        if isinstance(right, str) and not legacy:       # 파이썬처럼 대소문자를 가린다.
            if not isinstance(left, str):
                raise Fault("TEXT_REQUIRED", "글 안에서 찾을 것은 Text입니다.")
            return normalized_text(left) in normalized_text(right)
        if isinstance(right, dict) and not isinstance(right, (NounValue, Thing)) and not legacy:
            if not isinstance(left, str):
                raise Fault("TEXT_REQUIRED", "레코드에 있는지 묻는 키는 Text입니다.")
            return left in right
        if not isinstance(right, list):
            raise Fault("LIST_REQUIRED", "in의 오른쪽은 List입니다. 문자열 부분 검색에는 contains(text, part)를 쓰세요."
                        if legacy else "in의 오른쪽은 List, Text(부분 글자), Record(키)입니다.")
        return list_membership(left, right)
    if op == "+" and isinstance(left, str) and isinstance(right, str):
        return left + right
    if op == "+" and isinstance(left, list) and isinstance(right, list):
        return left + right
    operation = {"+": operator.add, "-": operator.sub, "*": operator.mul,
                 "/": operator.truediv, "//": operator.floordiv, "%": operator.mod, "**": operator.pow}[op]
    if legacy:
        if op == "**" and isinstance(right, (int, float, Decimal)) and abs(right) > 10000:
            raise Fault("ARITHMETIC_BUDGET", "거듭제곱 지수 예산을 초과했습니다.", kind="budget")
        return operation(left, right)
    try:
        a, b = arithmetic_numbers([left, right])
    except ValueError as error:
        from common.value_semantics import numeric_value
        odd = next((v for v in (left, right) if isinstance(v, (bool, list)) or numeric_value(v) is None), None)
        raise Fault("NUMBER_REQUIRED", (str(error) + " " + not_a_number_hint(odd, op)).strip()) from error
    if op == "**" and abs(b) > 10000:
        raise Fault("ARITHMETIC_BUDGET", "거듭제곱 지수 예산을 초과했습니다.", kind="budget")
    # Keep floor division/remainder's existing sign convention for Decimal.
    if op in ("//", "%") and any(isinstance(n, Decimal) for n in (a, b)):
        quotient, remainder = divmod(a, b)
        if remainder and (a < 0) != (b < 0):
            quotient -= 1
            remainder += b
        return int(quotient) if op == "//" else remainder
    if op in ("/", "**") and any(isinstance(n, Decimal) for n in (a, b)):
        # 십진 계산이 반올림됐으면(끝없는 몫·분수 거듭제곱) 그 값은 근사값이다 — 28자리 십진수로 들고
        # 다니지 않고 실수로 돌려준다. 정확히 떨어진 결과(0.3/0.1 = 3)는 십진수 그대로다.
        from decimal import Inexact, localcontext
        with localcontext() as context:
            context.clear_flags()
            result = operation(a, b)
            inexact = context.flags[Inexact]
        return float(result) if inexact and isinstance(result, Decimal) else result
    result = operation(a, b)
    if isinstance(result, complex):
        raise Fault("NUMBER_REQUIRED", "음수의 분수 거듭제곱은 실수가 아닙니다.")
    return int(result) if op == "//" else result


def pure_call(name, args, *, tick=lambda: None, callback=None):
    check_arity(name, len(args))
    if name in CONTRACTS:
        return value_call(name, args, tick, callback)
    check_arity(name, len(args))
    first = args[0]
    if name == "len":
        if isinstance(first, NounValue):
            return len(first.rows)
        if not isinstance(first, (str, list, dict)):
            raise Fault("SIZED_REQUIRED", "len에는 Text, List, Record가 필요합니다.")
        return len(normalized_text(first) if isinstance(first, str) else first)
    if name == "coalesce":
        return next((value for value in args if value is not None), None)
    if name == "isinstance":
        asked = args[1]
        if not isinstance(asked, str):      # `$f = isinstance` 로 넘겨 부르면 종류 이름이 내장 함수 값으로 온다
            given = asked if isinstance(asked, list) else [asked]
            asked = kinds_text([item.name if isinstance(item, Builtin) else None for item in given])
        return diagnostic_type(first) in asked.split("|")
    if name in ("has", "get"):
        if not isinstance(first, dict) or not isinstance(args[1], str):
            raise Fault("RECORD_REQUIRED", "has/get은 Record와 Text 키를 받습니다.",
                        details={"ibl_type": diagnostic_type(first), "key_type": diagnostic_type(args[1]),
                                 "operation": name})
        # get 의 기본값은 생략하면 null 이다(2026-09-30 개정).
        return args[1] in first if name == "has" else first.get(args[1], args[2] if len(args) > 2 else None)
    if name == "json":
        # Unit/Result/Callable are not silently serialized as business JSON.
        try:
            return json.dumps(public_result(first, strict=True), ensure_ascii=False, allow_nan=False)
        except ValueError as error:
            raise Fault(getattr(error, "code", "NON_JSON_RESULT"), str(error),
                        details=getattr(error, "details", None)) from error
    if name == "number":
        try:
            return number(first)
        except Fault as error:
            if len(args) == 2 and error.code == "NUMBER_REQUIRED":
                return args[1]
            raise
    if name == "text":
        return scalar_text(first)
    if name == "abs":
        return abs(number(first))
    if name == "round":
        if len(args) == 2:
            from common.value_semantics import integer_value
            digits = integer_value(args[1])   # 값이 정수인 Number(2.0·4/2)는 자릿수로 받는다 — 인덱스와 같은 판정
            if digits is None:
                raise Fault("INTEGER_REQUIRED", "round의 자릿수는 정수입니다.")
            return round(number(first), digits)
        return round(number(first))
    if name in ("min", "max", "sum"):
        values = first if len(args) == 1 and isinstance(first, list) else args
        if name != "sum" and not values:
            raise Fault("VALUE", f"빈 목록에는 {name}이 없습니다: len($목록) == 0 ? 기본값 : {name}($목록)")
        if name != "sum" and any(isinstance(value, (str, list, Thing)) for value in values):
            return _extreme(name, values, tick)      # 글자·묶음·사물 — sorted 와 같은 순서 정본
        numbers = []
        for value in values:
            tick()
            if isinstance(value, str):
                raise Fault("NUMBER_REQUIRED", "sum은 Number 전용입니다. 글자를 잇는 것은 \"\".join($목록)입니다.")
            numbers.append(number(value))
        numbers = arithmetic_numbers(numbers)
        return {"min": min, "max": max, "sum": sum}[name](numbers)
    if name == 'propagate':
        if isinstance(first, ResultValue) and first.ok:
            return first.value
        propagate_failure(first.failure if isinstance(first, ResultValue) else None)
    if name in ("is_ok", "unwrap", "error_of"):
        if not isinstance(first, ResultValue):
            raise Fault("RESULT_REQUIRED", f"{name}에는 Result가 필요합니다.")
        if name == "is_ok":
            return first.ok
        if name == "unwrap":
            if not first.ok:
                raise Fault("UNWRAP_ERR", "Err은 unwrap할 수 없습니다.", details=projection(first.error))
            return first.value
        if first.ok:
            raise Fault("ERROR_OF_OK", "Ok에는 오류가 없습니다.")
        return first.error
    raise Fault("BUILTIN", f"직접 실행할 수 없는 내장 함수: {name}")


def callable_identity(value, *, node_map=None):
    """Private request identity, bounded by unique captured values (not DAG paths).

    Ordinary values keep their existing tagged wire identity. Callable nodes contribute
    only hashes and definition references; captures never enter public reports.
    """
    from common.expression_ir import digest, pack
    node_map = node_map or {}
    memo = {}
    active = set()
    def visit(item):
        if isinstance(item, (Closure, CallableRef, Builtin)):
            identity = id(item)
            if identity in memo:
                return memo[identity]
            if identity in active:
                raise Fault('CALLABLE_CYCLE', '순환 부품 캡처는 지원하지 않습니다.')
            active.add(identity)
            if isinstance(item, Closure):
                data = {'body': node_map.get(item.body.id, item.body.id), 'params': item.params,
                        'captures': {k: visit(b.value) for k, b in sorted(item.env.items())}}
            elif isinstance(item, CallableRef):
                data = {'node': item.node, 'action': item.action, 'symbol': node_map.get(item.symbol, item.symbol)}
            else:
                data = {'builtin': item.name}
            result = ['callable', digest(pack(data))]
            memo[identity] = result
            active.remove(identity)
            return result
        if isinstance(item, Quantifier):
            return ["quantifier", item.mode, item.count, visit(item.value)]
        if isinstance(item, NounValue):
            # 읽은 때는 요청의 신원이 아니다 — 재개한 실행이 같은 행으로 같은 호출을 알아본다.
            return ["noun", item.roles, item.bare, item.complete, [visit(row) for row in item.rows]]
        if isinstance(item, ResultValue):
            return ["result", item.ok, visit(item.value), visit(item.error)]
        if isinstance(item, dict) and all(isinstance(k, str) for k in item):
            return ['record', [[k, visit(v)] for k, v in item.items()]]
        if isinstance(item, (list, tuple)):
            return ['list', [visit(v) for v in item]]
        return pack(item)
    return visit(value)


def propagate_failure(failure):
    """Only interpreter-owned failure capabilities can re-enter control flow."""
    if not isinstance(failure, Fault):
        raise Fault('FAILURE_CAPABILITY', '원래 실패의 실행 문맥이 없습니다. 전송된 진단은 재전파 권한이 아닙니다.', kind='protocol')
    clone = Fault(failure.code, str(failure), failure.node, kind=failure.kind,
                  partial=failure.partial, details=dict(failure.details))
    clone.frames, clone.evidence = list(failure.frames), list(failure.evidence)
    raise clone
