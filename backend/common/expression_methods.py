"""파이썬 이름의 순수 함수와 메서드 — 값 쪽(2026-12-23 언어 개정, 사용자 승인).

정본 설계 = docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md. 파이썬과 같은 값을 내거나 이유를 말하며
거절한다. 점으로 시작하는 이름은 파서가 만드는 내부 이름이라 프로그램에 적을 수 없다: `.split` 은
`값.split(…)`, `.format` 은 `f"{$값:서식}"` 이다. 효과 없음.
"""
import re
from decimal import Decimal

from common import expression_modules
from common.expression_ir import Fault
from common.expression_things import NounValue, Thing
from common.value_semantics import integer_value, normalized_text, values_equal, TextView

# 이미 있는 함수와 뜻이 같은 것 — 검사도 실행도 그 함수 하나가 맡는다.
SAME = {'str': 'text', '.get': 'get', '.keys': 'keys', '.values': 'values', '.items': 'entries',
        '.split': 'split', '.strip': 'strip', '.lower': 'lower', '.upper': 'upper', '.replace': 'replace'}

_FLAG = (1, 1, ('Text',), 'Bool')
_TRIM = (1, 2, ('Text', 'Text|Null'), 'Text')
_PAD = (2, 3, ('Text', 'Number', 'Text'), 'Text')

# 이름 -> (최소 인자, 최대 인자, 위치별 형, 결과 형). 메서드의 첫 인자는 점 앞의 값이다.
CONTRACTS = {
    'str': (1, 1, ('Text|Number|Bool',), 'Text'),
    'int': (1, 2, ('Text|Number', 'Number'), 'Number'),
    'float': (1, 1, ('Text|Number',), 'Number'),
    'range': (1, 3, ('Number', 'Number', 'Number'), 'List<Number>'),
    'reversed': (1, 1, ('Text|List',), 'List'),
    'list': (1, 1, ('Text|List|Record',), 'List'),
    'dict': (1, 1, ('Record|List<List>',), 'Record'),
    '.get': (2, 3, ('Record', 'Text', 'Unknown'), 'Unknown'),
    '.keys': (1, 1, ('Record',), 'List<Text>'),
    '.values': (1, 1, ('Record',), 'List'),
    '.items': (1, 1, ('Record',), 'List<List>'),
    '.split': (1, 3, ('Text', 'Text|Null', 'Number'), 'List<Text>'),
    '.rsplit': (1, 3, ('Text', 'Text|Null', 'Number'), 'List<Text>'),
    '.partition': (2, 2, ('Text', 'Text'), 'List<Text>'), '.rpartition': (2, 2, ('Text', 'Text'), 'List<Text>'),
    '.strip': _TRIM, '.lstrip': _TRIM, '.rstrip': _TRIM,
    '.lower': (1, 1, ('Text',), 'Text'), '.upper': (1, 1, ('Text',), 'Text'),
    '.title': (1, 1, ('Text',), 'Text'), '.capitalize': (1, 1, ('Text',), 'Text'),
    '.casefold': (1, 1, ('Text',), 'Text'), '.swapcase': (1, 1, ('Text',), 'Text'),
    '.replace': (3, 4, ('Text', 'Text', 'Text', 'Number'), 'Text'),
    '.join': (2, 2, ('Text', 'List<Text>'), 'Text'),
    '.splitlines': (1, 1, ('Text',), 'List<Text>'),
    '.startswith': (2, 2, ('Text', 'Text|List<Text>'), 'Bool'), '.endswith': (2, 2, ('Text', 'Text|List<Text>'), 'Bool'),
    '.removeprefix': (2, 2, ('Text', 'Text'), 'Text'), '.removesuffix': (2, 2, ('Text', 'Text'), 'Text'),
    '.isdigit': _FLAG, '.isalpha': _FLAG, '.isalnum': _FLAG, '.isspace': _FLAG, '.isnumeric': _FLAG,
    '.islower': _FLAG, '.isupper': _FLAG,
    '.zfill': (2, 2, ('Text', 'Number'), 'Text'), '.ljust': _PAD, '.rjust': _PAD, '.center': _PAD,
    '.find': (2, 4, ('Text', 'Text', 'Number', 'Number'), 'Number'),
    '.rfind': (2, 4, ('Text', 'Text', 'Number', 'Number'), 'Number'),
    '.index': (2, 2, ('Text|List', 'Unknown'), 'Number'),
    '.count': (2, 2, ('Text|List', 'Unknown'), 'Number'),
    # 표기를 풀 때만 쓰는 것
    '.format': (2, 2, ('Text|Number', 'Text'), 'Text'),
    '.repeat': (2, 2, ('Text|List', 'Number'), 'Unknown'),
    '.flat': (1, 1, ('List<List>',), 'List'),
    '.rows': (2, 2, ('List', 'Number'), 'List'),
    '.unpack': (2, 2, ('List', 'Number'), 'List'),
}
CONTRACTS.update(expression_modules.CONTRACTS)
INTERNAL = {'.format', '.repeat', '.flat', '.rows', '.unpack'}
METHODS = frozenset(name[1:] for name in CONTRACTS if name[0] == '.' and name not in INTERNAL)

# 받지 않는 메서드 — 값이 바뀌지 않는 언어에서 대신 쓰는 꼴을 말한다.
METHOD_HINTS = {
    'append': '$목록 += [값]', 'extend': '$목록 += $다른목록', 'insert': '$목록[:n] + [값] + $목록[n:]',
    'sort': '$목록 = sorted($목록)', 'reverse': '$목록 = reversed($목록)', 'pop': '$목록[-1] 과 $목록[:-1]',
    'remove': '[x for x in $목록 if x != 값]', 'clear': '$목록 = []', 'copy': '그대로 쓰면 됩니다(값은 바뀌지 않습니다)',
    'update': '{**$레코드, 키:값}', 'setdefault': '$레코드.get("키", 기본값)', 'add': '$목록 += [값]',
    'format': 'f"{$값}"', 'encode': '글자 그대로 넘기세요(UTF-8 바이트 수는 등록 스크립트 글도구가 셉니다)',
    'is_integer': '$수 % 1 == 0', 'fromkeys': '겹침 없애기는 unique($목록), 같은 값으로 채우기는 {k: 값 for k in $키}',
    'decode': '글자 그대로 쓰세요', 'isdecimal': '$글.isdigit()', 'expandtabs': '$글.replace("\t", "    ")',
    'union': 'union($a, $b)', 'intersection': 'intersection($a, $b)', 'difference': 'difference($a, $b)',
}


def method_hint(name):
    if name in METHOD_HINTS:
        return f'값.{name}(…)은 받지 않습니다. 이렇게 쓰세요: {METHOD_HINTS[name]}'
    return None


_SPEC = re.compile(r'(?:(?P<fill>.)?(?P<align>[<>=^]))?(?P<sign>[-+ ])?(?P<alt>#)?(?P<zero>0)?(?P<width>\d+)?'
                   r'(?P<group>[,_])?(?:\.(?P<precision>\d+))?(?P<type>[a-zA-Z%])?', re.S)
_INTEGER = re.compile(r'\s*[+-]?\d+(?:_\d+)*\s*')
_SHAPE = 10000


def valid_spec(spec):
    match = _SPEC.fullmatch(spec)
    return bool(match) and all(int(match[k] or 0) <= _SHAPE for k in ('width', 'precision'))


def _format(value, spec):
    """파이썬 서식 규칙. 숫자는 십진수로 세어 반올림한다(예외 표)."""
    if not valid_spec(spec):
        raise Fault('FORMAT_SPEC', f'서식을 읽을 수 없습니다: {spec!r}. 예: ,.0f · .1% · >10 · 05d')
    kind = _SPEC.fullmatch(spec)['type']
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise Fault('FORMAT_SPEC', '서식에는 Text 또는 Number만 씁니다. 다른 값은 먼저 글자나 숫자로 바꾸세요.')
    if not isinstance(value, str):
        whole = integer_value(value)
        if kind in ('d', 'b', 'o', 'x', 'X', 'c', 'n') and whole is not None or whole is not None and kind is None:
            value = whole
        elif isinstance(value, Decimal) and (kind in ('e', 'E', 'g', 'G', 'n')
                                             or kind is None and _SPEC.fullmatch(spec)['precision']):
            value = float(value)
    try:
        return format(value, spec)
    except (ValueError, OverflowError) as exc:
        hint = ' 글자로 온 숫자는 number($값)으로 바꾼 뒤 서식을 쓰세요.' if isinstance(value, str) else ''
        raise Fault('FORMAT_SPEC', f'이 값에는 쓸 수 없는 서식입니다: {spec!r}.{hint}') from exc


def _whole(value, name):
    whole = integer_value(value)
    if whole is None:
        raise Fault('INTEGER_REQUIRED', f'{name}에는 정수가 필요합니다.')
    return whole


def iterate(value, tick):
    """파이썬의 순회 — 목록은 원소, 글은 글자, 레코드는 키."""
    if isinstance(value, NounValue):
        value = value.rows
    if isinstance(value, Thing) or not isinstance(value, (list, str, dict)):
        raise Fault('LIST_REQUIRED', '차례로 꺼낼 수 있는 것은 List, Text(글자), Record(키)입니다.')
    out = []
    for item in normalized_text(value) if isinstance(value, str) else value:
        tick()
        out.append(item)
    return out


def _number_from_text(name, value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise Fault('NUMBER_REQUIRED', f'{name}에는 Text 또는 Number가 필요합니다.')
    if name == 'int':
        if isinstance(value, str):
            if not _INTEGER.fullmatch(value) or len(value) > 4000:
                raise Fault('NUMBER_REQUIRED', f'int(): 정수로 읽을 수 없습니다: {value[:80]!r}. '
                                               '쉼표나 소수점이 있는 숫자 글자는 number(값)으로 읽으세요.')
            return int(value)
        return int(value)
    if isinstance(value, str):
        try:
            number = Decimal(value.strip()) if float(value) == float(value) else None
        except (ValueError, ArithmeticError):
            number = None
        if number is None or not number.is_finite():
            raise Fault('NUMBER_REQUIRED', f'float(): 유한한 숫자로 읽을 수 없습니다: {value[:80]!r}. '
                                           '쉼표가 있는 숫자 글자는 number(값)으로 읽으세요.')
        return number
    return value


def _receiver(name, value, kinds):
    if not isinstance(value, kinds) or isinstance(value, (Thing, NounValue)) and str in kinds:
        raise Fault('METHOD_RECEIVER', f'.{name}(…)은 {"Text" if kinds == (str,) else "Text 또는 List"}의 메서드입니다.')
    return value


def call(name, args, tick, callback=None):
    if name in expression_modules.CONTRACTS:
        return expression_modules.call(name, args, tick, callback)
    from common.expression_functions import text
    first = args[0]
    if name == 'int' and len(args) > 1 and args[1] is not None:
        base = _whole(args[1], '밑')
        try:
            return int(text(first).strip(), base)        # int("ff", 16) — 파이썬과 같은 값
        except ValueError:
            raise Fault('NUMBER_REQUIRED', f'int(): {base}진수로 읽을 수 없습니다: {str(first)[:80]!r}.') from None
    if name in ('int', 'float'):
        return _number_from_text(name, first)
    if name == 'range':
        bounds = [_whole(a, 'range') for a in args]
        if len(bounds) == 3 and bounds[2] == 0:
            raise Fault('INTEGER_REQUIRED', 'range의 간격은 0일 수 없습니다.')
        out = []
        for value in range(*bounds):
            tick()
            out.append(value)
        return out
    if name in ('list', 'reversed'):
        if name == 'reversed' and isinstance(first, dict) and not isinstance(first, NounValue):
            raise Fault('LIST_REQUIRED', 'reversed에는 List 또는 Text가 필요합니다.')
        items = iterate(first, tick)
        return items[::-1] if name == 'reversed' else items
    if name == 'dict':
        if isinstance(first, dict):
            return dict(first)
        from common.expression_functions import call as value_call
        return value_call('from_entries', args, tick)
    if name == '.format':
        return _format(first, text(args[1]))
    if name == '.repeat':
        count = max(0, _whole(args[1], '되풀이 횟수'))
        for _ in range(len(first) * count):
            tick()
        return first * count
    if name == '.flat':
        out = []
        for part in first:
            for item in part:
                tick()
                out.append(item)
        return out
    if name in ('.rows', '.unpack'):
        count = args[1]
        for row in first if name == '.rows' else [first]:
            tick()
            if not isinstance(row, list) or len(row) != count:
                size = f'{len(row)}개짜리 목록' if isinstance(row, list) else '목록이 아닌 값'
                raise Fault('UNPACK', f'풀어 받을 이름은 {count}개인데 값은 {size}입니다. '
                                      f'앞의 {count}개만 쓰려면 값[0:{count}]로 자르세요.')
        return first
    method = name[1:]
    if method in ('index', 'count'):
        _receiver(method, first, (str, list))
        if isinstance(first, list):
            hits = []
            for position, item in enumerate(first):
                tick()
                if values_equal(item, args[1]):
                    hits.append(position)
                    if method == 'index':
                        return position
            if method == 'count':
                return len(hits)
            raise Fault('NOT_FOUND', '목록에 그 값이 없습니다. 있는지는 `값 in $목록`으로 먼저 물으세요.')
        position = normalized_text(first).find(normalized_text(text(args[1])))
        if method == 'count':
            return normalized_text(first).count(normalized_text(args[1]))
        if position < 0:
            raise Fault('NOT_FOUND', '글에 그 글자가 없습니다. 있는지는 `"글자" in $글`로 먼저 물으세요.')
        return position
    source = normalized_text(_receiver(method, first, (str,)))
    if method == 'join':
        from common.expression_functions import call as value_call
        return value_call('join', [source, args[1]], tick)
    rest = [None if a is None else normalized_text(a) if isinstance(a, str) else a for a in args[1:]]
    if method in ('zfill', 'ljust', 'rjust', 'center'):
        rest[0] = _whole(rest[0], '폭')
        if rest[0] > _SHAPE:
            raise Fault('TEXT_BUDGET', f'글의 폭은 {_SHAPE}자까지입니다.')
        if len(rest) > 1 and len(text(rest[1])) != 1:
            raise Fault('TEXT_REQUIRED', '채울 글자는 한 글자입니다.')
    if method in ('startswith', 'endswith') and isinstance(rest[0], list):
        rest[0] = tuple(text(part) for part in rest[0])      # 여럿 가운데 하나 — 파이썬의 튜플 자리
    result = getattr(source, method)(*rest)
    if first != source:
        result = _kept(method, first, source, rest, result)
    if isinstance(result, tuple):
        result = list(result)
    if isinstance(result, list):
        for _ in result:
            tick()
    return result


def _kept(method, raw, source, rest, result):
    """NFC 가 아닌 원문에서 잘라 낸 결과 — 자리는 NFC 로 세고 조각은 원문 그대로 돌려준다.

    값의 뜻(저장 원문은 바꾸지 않는다)을 split·strip·슬라이스와 같게 지킨다. 자모가 풀린 한글(맥의
    파일 이름)이 메서드에 따라 말없이 합쳐진 글자로 바뀌면, 같은 이름이 글자 수와 바이트가 다른 값이 된다."""
    view = TextView(raw)
    cut, end = view.fragment, len(source)
    if method in ('removeprefix', 'removesuffix'):
        return cut(end - len(result), end) if method == 'removeprefix' else cut(0, len(result))
    if method in ('partition', 'rpartition'):
        head, middle = len(result[0]), len(result[0]) + len(result[1])
        return [cut(0, head), cut(head, middle), cut(middle, end)]
    if method == 'splitlines':
        out, position = [], 0
        for line, whole in zip(result, source.splitlines(True)):
            out.append(cut(position, position + len(line)))
            position += len(whole)
        return out
    if method == 'rsplit':
        out, position = [], 0
        for part in result:
            position = source.index(part, position)
            out.append(cut(position, position + len(part)))
            position += len(part)
        return out
    if method in ('title', 'capitalize', 'casefold', 'swapcase'):
        return getattr(raw, method)()
    if method in ('zfill', 'ljust', 'rjust', 'center') and source in result:
        position = result.index(source)
        return result[:position] + raw + result[position + len(source):]
    return result


def result_type(compiler, node, name, types, fallback, apply):
    """계약표보다 자세히 아는 결과 형."""
    from ibl_v2_types import Type, UNKNOWN, TEXT, NEVER, alternatives, join
    if name in expression_modules.CONTRACTS:
        return expression_modules.result_type(compiler, node, name, types, fallback, apply)
    if not types:
        return fallback
    if name in ('list', 'reversed', '.rows', '.unpack'):
        result = NEVER
        for member in alternatives(types[0]):
            if member.kind == 'List':
                kept = member if name != 'reversed' else Type('List', item=member.item or UNKNOWN)
                result = join(result, kept)
            else:
                result = join(result, Type('List', item=TEXT if member.kind in ('Text', 'Record') else UNKNOWN))
        if name == '.unpack' and types[0].kind == 'List' and types[0].positions is not None \
                and len(types[0].positions) != types[1].literal:
            compiler.issue(node, 'UNPACK', f'풀어 받을 이름은 {types[1].literal}개인데 값은 {len(types[0].positions)}개입니다.')
        return result
    if name == '.repeat':
        return TEXT if types[0].kind == 'Text' else Type('List', item=types[0].item or UNKNOWN) \
            if types[0].kind == 'List' else UNKNOWN
    if name == '.flat' and types[0].kind == 'List':
        result = NEVER
        for member in alternatives(types[0].item or UNKNOWN):
            result = join(result, (member.item or UNKNOWN) if member.kind == 'List' else UNKNOWN)
        return Type('List', item=result)
    return fallback
