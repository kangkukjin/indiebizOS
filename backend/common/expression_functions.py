"""Value-library contracts shared by both expression frontends.

No effects and no private equality policy. Iteration reports work to the host's
budget; stable list set operations retain the first representative value.
"""
from functools import cmp_to_key
from common import expression_methods
from common.expression_ir import Fault
from common.value_semantics import (values_equal, compare_order, text_match,
                                    equality_bucket, normalized_text, sort_records, TextView)

# name -> (minimum arity, maximum arity, positional types, result type)
CONTRACTS = {
    'split': (1, 3, ('Text', 'Text|Null', 'Number'), 'List<Text>'),
    'replace': (3, 4, ('Text', 'Text', 'Text', 'Number'), 'Text'),
    'strip': (1, 2, ('Text', 'Text|Null'), 'Text'),
    'upper': (1, 1, ('Text',), 'Text'),
    'lower': (1, 1, ('Text',), 'Text'),
    # 세 번째 인자 exact(기본 false): true 면 대소문자를 가리는 부분 문자열 판정(NFC 만) — 약어(AI·LLM·fMRI)
    # 필터가 'pAInting' 을 AI 로 읽던 거짓 양성(2026-09-29 언어 개정, 상상훈련 77회차 G77-1·사용자 판정).
    # 첫 인자가 목록이면 `값 in 목록`과 같은 뜻이다(2026-12-23 언어 개정 — 실행 기록에서 한 달 9번 거절된 꼴).
    'contains': (2, 3, ('Text', 'Text', 'Bool'), 'Bool'),
    # 두 인자의 순서를 묻지 않는다(2026-12-05 언어 개정, 사용자 승인): 구분자는 Text, 합칠 것은 목록이라
    # 타입이 자리를 가린다. join(목록, 구분자)로 쓴 호출이 검사에서 거절되던 것(실행 기록 11건)을 받는다.
    # 표기의 기준 순서는 그대로 join(구분자, 목록)이다.
    'join': (2, 2, ('Text', 'List<Text>'), 'Text'),
    'unique': (1, 1, ('List',), 'List'),
    'union': (2, 1000, ('List',), 'List'),
    'intersection': (2, 2, ('List', 'List'), 'List'),
    'difference': (2, 2, ('List', 'List'), 'List'),
    'zip': (1, 1000, ('List',), 'List<List>'),
    'enumerate': (1, 2, ('List', 'Number'), 'List<List>'),
    'any': (1, 1, ('List<Bool>',), 'Bool'),
    'all': (1, 1, ('List<Bool>',), 'Bool'),
    'sorted': (1, 3, ('List', 'Text|Callable|Null', 'Bool'), 'List'),
    'map': (2, 2, ('List', 'Callable'), 'List'),
    'filter': (2, 2, ('List', 'Callable'), 'List'),
    'format_number': (2, 2, ('Number', 'Text'), 'Text'),
    'keys': (1, 1, ('Record',), 'List<Text>'),
    'values': (1, 1, ('Record',), 'List'),
    'entries': (1, 1, ('Record',), 'List<List>'),
    'from_entries': (1, 1, ('List<List>',), 'Record'),
    # 날짜 산술(2026-09-29 언어 개정, 상상훈련 75회차 G75-1·사용자 판정): ISO 8601 표기를 받는 순수 함수.
    'date_add': (2, 2, ('Text', 'Number'), 'Text'),
    'date_diff': (2, 2, ('Text', 'Text'), 'Number'),
    'month_end': (1, 1, ('Text',), 'Text'),
    # 글자 뜯기(2026-12-17 언어 개정, 사용자 승인): 수집한 원문에서 위치를 찾고·되풀이 덩어리를 행으로 뽑고·
    # 본문 속 JSON 을 값으로 여는 일이 언어에 없어, 실행자가 저장본을 셸의 파이썬으로 열던 자리(30일 892건).
    # 위치는 len·슬라이스와 같은 NFC 관점이다 — find 의 결과를 그대로 $글[$i:$i+1500] 에 쓴다.
    'find': (2, 3, ('Text', 'Text', 'Number'), 'Number|Null'),
    'find_all': (2, 3, ('Text', 'Text', 'Number'),
                 {'$list': {'$closed': True, 'text': 'Text', 'start': 'Number', 'end': 'Number',
                            'groups': 'List', 'named': 'Record'}}),   # 맞지 않은 선택 묶음은 null
    'from_json': (1, 1, ('Text',), 'Unknown'),
    # 명사(2026-12-22 언어 개정, 사용자 승인): 사물 만들기·역할 자리의 양·근거. 정본 = expression_nouns.
    'thing': (2, 3, ('Text', 'Unknown', 'Unknown'), 'Unknown'),
    'every': (1, 1, ('Unknown',), 'Unknown'),
    'atleast': (2, 2, ('Number', 'Unknown'), 'Unknown'),
    'none': (1, 1, ('Unknown',), 'Unknown'),
    'through': (1, 1, ('Unknown',), 'Unknown'),
    'why': (2, 2, ('Unknown', 'Unknown'), 'List<List>'),
}

CONTRACTS.update(expression_methods.CONTRACTS)


def text(value):
    if not isinstance(value, str):
        raise Fault('TEXT_REQUIRED', '문자열 연산에는 Text가 필요합니다. 변환은 text()/json()으로 명시하세요.')
    return value


def integer(value):
    if type(value) is not int:
        raise Fault('INTEGER_REQUIRED', '정수가 필요합니다.')
    return value


def listing(value):
    if not isinstance(value, list):
        raise Fault('LIST_REQUIRED', '목록 연산에는 List가 필요합니다.')
    return value


# 여러 키 정렬의 안내 — 실제로 서는 꼴만 말한다(74회차 F74-1). 2026-12-23 개정으로 식에서는 묶음이
# 키가 된다(파이썬의 튜플 키와 같은 값). 표 동사의 by 는 열 목록을 받는다(앞 열부터).
_MULTI_KEY_HINT = ('여러 키로 정렬하려면 묶음을 키로 주세요: sorted($목록, key=lambda r: [r.a, r.b]). '
                   '표 동사는 열 목록을 받습니다: >> [table:sort]{by:["a", "b"]}.')


def _unordered_key_hint(left, right):
    from common.expression_things import Thing
    things = isinstance(left, Thing), isinstance(right, Thing)
    if any(things):
        return '사물은 사물끼리만 견줍니다(종류, 식별자 순). 이름순은 .label을 키로 주세요.'
    lists = isinstance(left, (list, tuple)), isinstance(right, (list, tuple))
    if all(lists):
        return ('묶음은 앞자리부터 견줍니다. 같은 자리에는 서로 견줄 수 있는 값이 와야 합니다(수끼리, 글자끼리, 사물끼리). '
                'null·참거짓·레코드가 든 자리에는 순서가 없습니다.')
    if any(lists):
        return '묶음과 낱값은 견줄 수 없습니다. 키를 모두 묶음으로 하거나 모두 낱값으로 하세요.'
    if isinstance(left, dict) or isinstance(right, dict):
        return '레코드에는 순서가 없습니다. 견줄 칸을 고르세요: key=lambda r: r.칸. ' + _MULTI_KEY_HINT
    if isinstance(left, bool) or isinstance(right, bool):
        return 'Bool 키는 순서가 없습니다. 조건 값으로 숫자 키를 만드세요: ($r) => $r.조건 ? 0 : 1.'
    return '키는 모두 Number, Text, 같은 종류의 시각, 사물이거나 그런 값의 묶음이어야 합니다.'


def _key_refusal(key):
    """레코드의 키가 못 되는 값 — 무엇이 왔는지에 따라 대신 쓸 꼴을 말한다."""
    from common.expression_things import Thing
    if isinstance(key, (Thing, list, tuple)):
        what = '사물' if isinstance(key, Thing) else '묶음'
        return (f'레코드의 키는 글자라서 {what}은(는) 키가 못 됩니다. {what}마다의 값은 행 목록으로 두세요: '
                f'[{{키:k, 행:list(g)}} for k, g in itertools.groupby(sorted($행, key=f), key=f)]. '
                '하나를 찾을 때는 [r for r in $행 if r.칸 == $찾는것].')
    if isinstance(key, (int, float)) and not isinstance(key, bool):
        return '레코드의 키는 글자입니다. 숫자를 말없이 글자로 바꾸지 않습니다. str($키)로 만들고 읽을 때도 글자로 읽으세요.'
    return '레코드의 키는 Text여야 합니다. 자동 변환하지 않습니다.'


def _moment(value, name):
    """날짜 함수의 입력 — 선언된 ISO 8601 표기만(수선·추측 없음, value_semantics 와 같은 판독)."""
    from common.value_semantics import datetime_value
    moment = datetime_value(value) if isinstance(value, str) else None
    if moment is None:
        raise Fault('DATE_REQUIRED', f'{name}에는 ISO 8601 날짜(YYYY-MM-DD) 또는 시각 텍스트가 필요합니다: {str(value)[:40]!r}')
    return moment, len(value.strip()) == 10


def _date_call(name, args):
    from datetime import timedelta
    import calendar
    moment, date_only = _moment(args[0], name)
    if name == 'date_add':
        days = integer(args[1])
        shifted = moment + timedelta(days=days)
        if date_only:
            return shifted.strftime('%Y-%m-%d')
        text_form = args[0].strip()
        # 입력의 구분자(T/공백)와 정밀도를 보존한다 — 결과가 같은 표기 계약 안에 머문다.
        out = shifted.isoformat(sep='T' if 'T' in text_form else ' ',
                                timespec='microseconds' if shifted.microsecond else
                                ('seconds' if text_form.count(':') >= 2 else 'minutes'))
        return out.replace('+00:00', 'Z') if text_form.endswith('Z') else out
    if name == 'date_diff':
        other, _ = _moment(args[1], name)
        # 달력 날짜의 차이(a − b, 일). 각 값이 적힌 날짜로 센다 — 시간대를 지어내지 않는다.
        return (moment.date() - other.date()).days
    last = calendar.monthrange(moment.year, moment.month)[1]
    return moment.date().replace(day=last).strftime('%Y-%m-%d')


def _text_call(name, args, tick):
    """원문 글자에서 위치·일치·구조를 얻는다. 효과 없음 — 읽은 글자 밖의 것을 지어내지 않는다."""
    source = text(args[0])
    if name == 'from_json':
        import json
        from common.value_semantics import parse_public_json
        try:
            value = parse_public_json(source)
        except (ValueError, RecursionError) as exc:
            where = f'{exc.lineno}행 {exc.colno}열: {exc.msg}' if isinstance(exc, json.JSONDecodeError) else str(exc)
            raise Fault('JSON_TEXT', f'from_json은 JSON 텍스트 전체를 받습니다({where[:160]}). '
                                     '글 속에 묻힌 JSON은 find_all이나 슬라이스로 그 구간만 떼어 넘기세요.',
                        details={'chars': len(source), 'head': source[:60]})
        pending = [value]
        while pending:   # 값의 크기만큼 일을 센다 — 큰 문서가 예산 밖에서 풀리지 않는다
            item = pending.pop()
            tick()
            if isinstance(item, dict):
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
        return value
    haystack = normalized_text(source)
    needle = normalized_text(text(args[1]))
    if name == 'find':
        if not needle:
            raise Fault('EMPTY_PATTERN', 'find의 찾을 글자는 비어 있을 수 없습니다.')
        start = 0 if len(args) < 3 else integer(args[2])
        if start < 0:
            raise Fault('INTEGER_REQUIRED', 'find의 시작 위치는 0 이상의 정수입니다.')
        found = haystack.find(needle, start)
        return None if found < 0 else found
    import re
    limit = None if len(args) < 3 else integer(args[2])
    if limit is not None and limit < 1:
        raise Fault('INTEGER_REQUIRED', 'find_all의 개수는 1 이상의 정수입니다.')
    try:
        pattern = re.compile(needle)
    except (re.error, RecursionError, OverflowError) as exc:
        raise Fault('PATTERN', f'find_all의 패턴은 정규식입니다: {str(exc)[:120]}. '
                               '글자 그대로 찾으려면 find(글, 글자)를 쓰세요.', details={'pattern': needle[:120]})
    if pattern.match(''):
        raise Fault('EMPTY_PATTERN', '빈 글자에도 맞는 정규식은 받지 않습니다. 한 글자 이상에 맞게 쓰세요.',
                    details={'pattern': needle[:120]})
    out = []
    for match in pattern.finditer(haystack):
        tick()
        out.append({'text': match.group(0), 'start': match.start(), 'end': match.end(),
                    'groups': list(match.groups()), 'named': match.groupdict()})
        if limit is not None and len(out) >= limit:
            break
    return out


def call(name, args, tick, callback=None):
    from common import expression_nouns
    if name in expression_methods.SAME:
        name = expression_methods.SAME[name]
        if name in ('text', 'get'):
            from common.expression_ops import pure_call
            return pure_call(name, args, tick=tick, callback=callback)
    elif name in expression_methods.CONTRACTS:
        return expression_methods.call(name, args, tick, callback)
    if name in expression_nouns.NOUN_CALLS:
        return expression_nouns.call(name, args, tick)
    if name in expression_nouns.SET_CALLS and any(isinstance(a, expression_nouns.NounValue) for a in args):
        return expression_nouns.set_call(name, args)
    if name not in ('keys', 'values', 'entries'):
        args = [expression_nouns.list_view(a) for a in args]
    first = args[0]
    if name in ('find', 'find_all', 'from_json'):
        return _text_call(name, args, tick)
    if name == 'format_number':
        import re
        from decimal import Decimal
        from common.value_semantics import numeric_value
        spec = text(args[1])
        if not re.fullmatch(r',?(?:\.(?:[0-9]|1[0-9]|2[0-8]))?[f%]', spec):
            raise Fault('NUMBER_FORMAT', '숫자 서식은 f 또는 %, 선택 쉼표와 소수 0~28자리입니다. 예: ",.2f", ".1%".')
        value = numeric_value(first, preserve_decimal=True)
        if isinstance(first, (bool, str)) or value is None:
            raise Fault('NUMBER_REQUIRED', 'format_number의 첫 인자는 유한 Number입니다.')
        value = value if isinstance(value, Decimal) else Decimal(str(value))
        if abs(value.adjusted()) > 10000:
            raise Fault('NUMBER_FORMAT', '숫자 표시 크기가 한도를 넘습니다.')
        return format(value, spec)
    if name in ('date_add', 'date_diff', 'month_end'):
        return _date_call(name, args)
    if name == 'join' and isinstance(first, list) and len(args) == 2 and isinstance(args[1], str):
        args = [args[1], first]  # join(목록, 구분자) — 타입이 자리를 가린다
        first = args[0]
    if name == 'contains' and isinstance(first, list):
        if len(args) == 3:
            raise Fault('ARGUMENT', 'contains(목록, 값)에는 exact를 쓰지 않습니다. 목록은 값이 같은지로 찾습니다.')
        from common.value_semantics import list_membership
        return list_membership(args[1], first)
    if name in ('split', 'replace', 'strip', 'upper', 'lower', 'contains', 'join'):
        s = text(first)
        if name == 'split':
            sep = None if len(args) < 2 or args[1] is None else text(args[1])
            limit = -1 if len(args) < 3 else integer(args[2])
            result = TextView(s).split(sep, limit)
            for _ in result:
                tick()
            return result
        if name == 'replace':
            return TextView(s).replace(text(args[1]), text(args[2]), -1 if len(args) < 4 else integer(args[3]))
        if name == 'strip':
            return TextView(s).strip(None if len(args) < 2 or args[1] is None else text(args[1]))
        if name in ('upper', 'lower'):
            return getattr(s, name)()
        if name == 'contains':
            if len(args) == 3:
                if type(args[2]) is not bool:
                    raise Fault('BOOL_REQUIRED', 'contains의 세 번째 인자 exact는 true/false입니다.')
                if args[2]:
                    return normalized_text(text(args[1])) in normalized_text(s)
            return text_match('contains', s, text(args[1]))
        parts = listing(args[1])
        for part in parts:
            tick()
            text(part)
        return s.join(text(part) for part in parts)
    if name in ('keys', 'values', 'entries'):
        if not isinstance(first, dict):
            raise Fault('RECORD_REQUIRED', 'Record가 필요합니다.')
        for _ in first:
            tick()
        return list(first) if name == 'keys' else list(first.values()) if name == 'values' else [list(x) for x in first.items()]
    rows = listing(first)
    if name == 'from_entries':
        out = {}
        for index, pair in enumerate(rows):
            tick()
            details = {'list_index': index}
            if not isinstance(pair, list) or len(pair) != 2:
                raise Fault('TYPE', 'from_entries의 각 항목은 [Text 키, 값] 두 원소 목록이어야 합니다.',
                            details=details)
            key, value = pair
            if not isinstance(key, str):
                raise Fault('TEXT_REQUIRED', _key_refusal(key), details=details)
            # Record 키는 원문 그대로다(entries/get/인덱싱과 같은 계약).
            if key in out:
                raise Fault('DUPLICATE_KEY', f'레코드에 중복 키가 있습니다: {key!r}. 뒤의 값으로 말없이 덮지 않습니다. '
                                             '키를 unique($목록)로 줄이거나, 세는 것이면 collections.Counter($목록), '
                                             '묶는 것이면 itertools.groupby(sorted($행, key=f), key=f)를 쓰세요.',
                            details={**details, 'key': key})
            out[key] = value
        return out
    if name in ('map', 'filter'):
        from common.expression_ops import Builtin, Closure
        if callback is None or not isinstance(args[1], (Builtin, Closure)):
            raise Fault('CALLABLE', f'{name}의 두 번째 인자는 함수입니다.')
        out = []
        for index, row in enumerate(rows):
            tick()
            try:
                value = callback(args[1], row)
                if name == 'filter' and type(value) is not bool:
                    raise Fault('BOOL_REQUIRED', 'filter 조건은 Bool이어야 합니다. 빈 값은 거짓이 아닙니다 — '
                                're.search(패턴, $글) != null, len($목록) > 0처럼 물으세요.')
            except Fault as exc:
                exc.details.setdefault('list_index', index)
                raise
            if name == 'map':
                out.append(value)
            elif value:
                out.append(row)
        return out
    if name in ('any', 'all'):
        # Validate the complete input even when the boolean result is known.
        for row in rows:
            tick()
            if type(row) is not bool:
                raise Fault('BOOL_REQUIRED', 'any/all은 List<Bool>을 받습니다.')
        return any(rows) if name == 'any' else all(rows)
    if name == 'enumerate':
        start = 0 if len(args) < 2 else integer(args[1])
        out = []
        for i, row in enumerate(rows, start):
            tick()
            out.append([i, row])
        return out
    if name == 'zip':
        lists = [listing(a) for a in args]
        out = []
        for row in zip(*lists):
            tick()
            out.append(list(row))
        return out
    if name == 'sorted':
        key = args[1] if len(args) > 1 else None
        reverse = args[2] if len(args) > 2 else False
        if type(reverse) is not bool:
            raise Fault('BOOL_REQUIRED', 'sorted의 reverse는 Bool입니다.')
        if isinstance(key, str):
            if any(not isinstance(row, dict) for row in rows):
                raise Fault('RECORD_REQUIRED', '필드 정렬에는 List<Record>가 필요합니다.')
            for _ in rows:
                tick()
            if rows and not any(key in row for row in rows):
                raise Fault('MISSING_FIELD', f'sorted 키가 입력 행에 없습니다: {key}')
            return sort_records(rows, key, descending=reverse)
        decorated = []
        for row in rows:
            tick()
            if key is None:
                k = row
            elif callback is not None:
                k = callback(key, row)
            else:
                raise Fault('CALLABLE', 'sorted의 key는 Text, Callable 또는 null입니다. ' + _MULTI_KEY_HINT)
            decorated.append((k, row))
        def compare(a, b):
            tick()
            order = compare_order(a[0], b[0])
            if order is None:
                raise Fault('UNORDERED', 'sorted의 키를 서로 비교할 수 없습니다. ' + _unordered_key_hint(a[0], b[0]))
            return order
        return [row for _, row in sorted(decorated, key=cmp_to_key(compare), reverse=reverse)]
    if name in ('unique', 'union', 'intersection', 'difference'):
        lists = [listing(a) for a in args]
        def add(index, value):
            tick()
            index.setdefault(equality_bucket(value), []).append(value)
        def member(value, index):
            tick()
            for item in index.get(equality_bucket(value), ()):
                tick()
                if values_equal(value, item):
                    return True
            return False
        right, selected, out = {}, {}, []
        if name in ('intersection', 'difference'):
            for row in lists[1]:
                add(right, row)
        sources = lists if name == 'union' else [rows]
        for source in sources:
            for row in source:
                tick()
                if name == 'intersection' and not member(row, right):
                    continue
                if name == 'difference' and member(row, right):
                    continue
                if not member(row, selected):
                    out.append(row)
                    add(selected, row)
        return out
    raise Fault('BUILTIN', f'알 수 없는 값 함수: {name}')
