"""파이썬 표준 라이브러리의 순수 계산 모음(2026-12-23 언어 개정 2단계, 사용자 승인).

정본 설계 = docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md 3.3. 계산은 파이썬이 하고 여기서는 값만 옮긴다.
부를 수 있는 것은 아래 표뿐이다. 시계·난수·파일·환경을 읽는 이름은 없다. 날짜와 시각은 ISO 글자다.
"""
import collections
import datetime
import itertools
import math
import re
import statistics
from decimal import Decimal

from common.expression_ir import Fault
from common.expression_things import NounValue, Thing
from common.value_semantics import (arithmetic_numbers, datetime_value, integer_value, normalized_text,
                                    values_equal)

MODULES = ('statistics', 'collections', 'itertools', 'math', 're', 'datetime')

_MATCH = {'$closed': True, 'text': 'Text', 'start': 'Number', 'end': 'Number', 'groups': 'List', 'named': 'Record'}
_ONE = (1, 1, ('Number',), 'Number')
_TWO = (2, 2, ('Number', 'Number'), 'Number')
_DATA = (1, 1, ('List',), 'Number')
_PAIR = (2, 2, ('List', 'List'), 'Number')
_ROWS = 'List|Text|Record'
_FIND = (2, 3, ('Text', 'Text', 'Number|Null'), 'Unknown')
_TIME = (1, 1, ('Text',), 'Text')

# 이름 -> (최소 인자, 최대 인자, 위치별 형, 결과 형)
CONTRACTS = {
    **{f'statistics.{n}': _DATA for n in ('mean', 'fmean', 'median', 'median_low', 'median_high', 'stdev', 'pstdev',
                                          'variance', 'pvariance')},
    'statistics.mode': (1, 1, (_ROWS,), 'Unknown'), 'statistics.multimode': (1, 1, (_ROWS,), 'List'),
    'statistics.quantiles': (1, 3, ('List', 'Number|Null', 'Text|Null'), 'List<Number>'),
    'statistics.correlation': _PAIR, 'statistics.covariance': _PAIR,
    'statistics.linear_regression': (2, 2, ('List', 'List'),
                                     {'$closed': True, 'slope': 'Number', 'intercept': 'Number'}),
    'collections.Counter': (1, 1, (_ROWS,), 'Record'),
    'itertools.pairwise': (1, 1, (_ROWS,), 'List<List>'),
    'itertools.accumulate': (1, 3, (_ROWS, 'Callable|Null', 'Unknown'), 'List'),
    'itertools.chain': (1, 1000, (_ROWS,), 'List'), 'itertools.chain.from_iterable': (1, 1, (_ROWS,), 'List'),
    'itertools.product': (1, 1000, (_ROWS,), 'List<List>'),
    'itertools.combinations': (2, 2, (_ROWS, 'Number'), 'List<List>'),
    'itertools.permutations': (1, 2, (_ROWS, 'Number|Null'), 'List<List>'),
    'itertools.groupby': (1, 2, (_ROWS, 'Callable|Null'), 'List<List>'),
    **{f'math.{n}': _ONE for n in ('floor', 'ceil', 'trunc', 'sqrt', 'exp', 'log2', 'log10', 'sin', 'cos', 'tan', 'asin',
                                   'acos', 'atan', 'radians', 'degrees', 'fabs', 'factorial')},
    'math.log': (1, 2, ('Number',), 'Number'),
    'math.atan2': _TWO, 'math.hypot': _TWO, 'math.pow': _TWO, 'math.comb': _TWO, 'math.perm': _TWO,
    'math.gcd': (1, 1000, ('Number',), 'Number'), 'math.lcm': (1, 1000, ('Number',), 'Number'),
    'math.prod': _DATA,
    're.findall': (2, 3, ('Text', 'Text', 'Number|Null'), 'List'),
    're.finditer': (2, 3, ('Text', 'Text', 'Number|Null'), {'$list': _MATCH}),
    're.search': _FIND, 're.match': _FIND, 're.fullmatch': _FIND,
    're.sub': (3, 5, ('Text', 'Text', 'Text', 'Number|Null', 'Number|Null'), 'Text'),
    're.split': (2, 4, ('Text', 'Text', 'Number|Null', 'Number|Null'), 'List'),
    're.escape': (1, 1, ('Text',), 'Text'),
    'datetime.date': (3, 3, ('Number',), 'Text'), 'datetime.datetime': (3, 7, ('Number',), 'Text'),
    'datetime.date.fromisoformat': _TIME, 'datetime.datetime.fromisoformat': _TIME,
    'datetime.datetime.strptime': (2, 2, ('Text', 'Text'), 'Text'),
    # 결과에 붙이는 메서드
    '.most_common': (1, 2, ('Record', 'Number|Null'), 'List<List>'),
    '.group': (1, 2, ('Record', 'Number|Text'), 'Text|Null'), '.groups': (1, 1, ('Record',), 'List'),
    '.groupdict': (1, 1, ('Record',), 'Record'),
    '.start': (1, 1, ('Record',), 'Number'), '.end': (1, 1, ('Record',), 'Number'),
    '.strftime': (2, 2, ('Text', 'Text'), 'Text'), '.isoformat': _TIME, '.date': _TIME,
    '.weekday': (1, 1, ('Text',), 'Number'), '.isoweekday': (1, 1, ('Text',), 'Number'),
    '.isocalendar': (1, 1, ('Text',), 'List<Number>'),
}
KEYWORDS = {
    'statistics.quantiles': ('', 'n', 'method'), 'itertools.groupby': ('', 'key'),
    'itertools.accumulate': ('', 'func', 'initial'), 're.sub': ('', '', '', 'count', 'flags'),
    're.split': ('', '', 'maxsplit', 'flags'),
    **{f're.{n}': ('', '', 'flags') for n in ('findall', 'finditer', 'search', 'match', 'fullmatch')},
}
CONSTANTS = {'math.pi': math.pi, 'math.e': math.e, 'math.tau': math.tau,
             **{f're.{n}': int(getattr(re, n)) for n in ('I', 'IGNORECASE', 'M', 'MULTILINE', 'S', 'DOTALL')}}
# `from datetime import datetime` 습관.
_ALIASES = {'datetime.strptime': 'datetime.datetime.strptime', 'datetime.fromisoformat': 'datetime.datetime.fromisoformat'}
_NAMES = {*CONTRACTS, *CONSTANTS, *_ALIASES}

_TODAY = '계산은 시계를 읽지 않습니다. 오늘은 [self:time]으로 받아 인자로 넘기세요.'
_HINTS = {
    'datetime.now': _TODAY, 'datetime.today': _TODAY, 'datetime.datetime.now': _TODAY, 'datetime.utcnow': _TODAY,
    'datetime.datetime.today': _TODAY, 'datetime.date.today': _TODAY, 'datetime.datetime.utcnow': _TODAY,
    'datetime.timedelta': '날짜는 글자입니다. 며칠 뒤는 date_add(날짜, 일수), 며칠 차이는 date_diff(나중, 먼저)입니다.',
    'collections.defaultdict': '없는 키의 기본값은 $t.get(키, 0)으로 읽습니다.',
    're.compile': '정규식 글자를 그대로 넘기세요: re.findall(정규식, 글).',
    'math.inf': '무한대는 값이 아닙니다. 비교할 첫 값이나 null로 시작하세요.',
    'math.nan': 'NaN은 값이 아닙니다. 모르는 값은 null입니다.',
    'math.isclose': 'abs($a - $b) < 0.000001로 쓰세요.',
    'itertools.islice': '목록을 자르세요: $목록[시작:끝].', 'itertools.count': 'range(시작, 끝)을 쓰세요.',
}
# 계산 모음이 아닌 흔한 모듈 — 대신 쓰는 꼴.
OTHER_MODULES = {
    'json': '읽기는 from_json(글), 쓰기는 json(값)입니다.', 'random': '계산에는 난수가 없습니다. 필요하면 [self:script]로 부르세요.',
    'os': '파일과 경로는 [self:read]·[self:list]가 맡습니다.', 'sys': '계산 밖의 일은 [self:script]로 부르세요.',
    'time': _TODAY, 'functools': 'reduce(목록, 초깃값, ($누적, $행)=>식)을 쓰세요.',
    'operator': 'lambda r: r.이름 처럼 쓰세요.', 'calendar': '달의 끝 날은 month_end(날짜)입니다.',
    'np': 'statistics·math를 쓰거나 [self:script]로 부르세요.', 'numpy': 'statistics·math를 쓰거나 [self:script]로 부르세요.',
    'pd': '표 계산은 [table:…]입니다.', 'pandas': '표 계산은 [table:…]입니다.',
    'date': '모듈 이름까지 쓰세요: datetime.date.fromisoformat(글).', 'timedelta': _HINTS['datetime.timedelta'],
}


def member(module, key):
    """`math.floor` 의 뜻 — ('literal', 값) 또는 ('builtin', 이름). 없으면 되는 것을 말하며 거절한다."""
    name = f'{module}.{key}'
    if name in CONSTANTS:
        return 'literal', CONSTANTS[name]
    name = _ALIASES.get(name, name)
    if name in CONTRACTS:
        return 'builtin', name
    held = sorted({n[len(module) + 1:].partition('.')[0] for n in _NAMES if n.startswith(module + '.')})
    raise Fault('BUILTIN', f'{name}은(는) 없습니다. ' + _HINTS.get(name, f'{module}에서 되는 것: {", ".join(held)}.'))


_DATE_FIELDS = {'year': '[0:4]', 'month': '[5:7]', 'day': '[8:10]', 'hour': '[11:13]', 'minute': '[14:16]'}


def date_field_hint(key):
    """날짜는 글자라 `.year` 가 없다 — 자르는 자리를 말한다."""
    return f'날짜는 글자입니다. int($날짜{_DATE_FIELDS[key]})로 읽으세요.' if key in _DATE_FIELDS else None


def other_module(node):
    """`json.loads(…)` — 내장 함수와 이름이 같은 다른 모듈을 부른 자리의 안내."""
    return OTHER_MODULES.get(node.data['name']) if node.kind == 'builtin' else None


def known(name):
    return name in _NAMES or name in ('datetime.date', 'datetime.datetime')


def namespace(name):
    """뒤에 `.이름` 이 이어질 수 있는 자리인가."""
    return name in MODULES or name in ('datetime.date', 'datetime.datetime', 'itertools.chain')


def home(name):
    """`floor` → `math.floor`. 모듈 이름 없이 부른 것을 되돌려 말할 때 쓴다."""
    return next((n for n in _NAMES if n[0] != '.' and n.rsplit('.', 1)[1] == name and n not in _ALIASES), None)


# ── 값 옮기기 ───────────────────────────────────────────────────────

def _scalar(value):
    from common.expression_ops import number
    if isinstance(value, bool):
        raise Fault('NUMBER_REQUIRED', '숫자가 필요합니다. 참거짓은 숫자가 아닙니다.')
    return number(value)


def _whole(value, name):
    whole = integer_value(value)
    if whole is None:
        raise Fault('INTEGER_REQUIRED', f'{name}에는 정수가 필요합니다.')
    return whole


def _numbers(name, value, tick, least=0):
    """숫자 목록. 글자 숫자는 sum 처럼 거절하고, 몇 번째가 숫자가 아닌지 말한다."""
    out = []
    for index, item in enumerate(_rows(value, tick)):
        if isinstance(item, (bool, str)) or not isinstance(item, (int, float, Decimal)):
            shown = 'null' if item is None else f'{str(item)[:40]!r}'
            raise Fault('NUMBER_REQUIRED', f'{name}: {index + 1}번째 값이 숫자가 아닙니다: {shown}. 먼저 거르거나 '
                                           '[number(x) for x in $목록]으로 바꾸세요.', details={'list_index': index})
        out.append(item)
    if len(out) < least:
        raise Fault('TOO_FEW', f'{name}에는 값이 {least}개 이상 필요한데 {len(out)}개입니다. '
                               f'len($목록) < {least}인 경우를 먼저 가르세요.', details={'count': len(out)})
    try:
        return arithmetic_numbers(out)
    except ValueError as exc:
        raise Fault('NUMBER_REQUIRED', str(exc)) from exc


def _rows(value, tick):
    from common.expression_methods import iterate
    return iterate(value, tick)


def _out(value):
    """딱 떨어지지 않은 십진수는 근사값이다 — 나눗셈과 같이 실수로 돌려준다."""
    if isinstance(value, Decimal):
        near = float(value)
        return value if math.isfinite(near) and Decimal(str(near)) == value else near
    if isinstance(value, float) and not math.isfinite(value):
        raise Fault('NUMBER_REQUIRED', '결과가 유한한 숫자가 아닙니다.')
    return value


def _lists(rows, tick):
    """파이썬이 차례로 내는 튜플을 목록으로 — 만들면서 예산을 센다."""
    out = []
    for row in rows:
        for _ in range(1 + len(row)):
            tick()
        out.append(list(row))
    return out


_COUNT_BY_GROUP = '[[k, len(g)] for k, g in itertools.groupby(sorted($목록))]'


def _hashable(name, rows, things=False):
    for index, row in enumerate(rows):
        if isinstance(row, Thing) and things:
            continue
        if isinstance(row, (Thing, list)):
            what = '사물' if isinstance(row, Thing) else '묶음'
            raise Fault('TYPE', f'{name}의 결과는 레코드이고 레코드의 키는 글자라서 {what}은(는) 세지 못합니다. '
                                f'{what}마다의 개수는 묶어서 셉니다: {_COUNT_BY_GROUP}',
                        details={'list_index': index})
        if isinstance(row, dict):
            raise Fault('TYPE', f'{name}은(는) 글자나 숫자를 셉니다. 셀 값을 고르세요: '
                                f'{name}([r.이름 for r in $목록])', details={'list_index': index})
    return rows


# ── 모듈 ────────────────────────────────────────────────────────────

def _statistics(name, args, tick):
    short = name.partition('.')[2]
    if short in ('mode', 'multimode'):
        rows = _hashable(name, _rows(args[0], tick), things=True)    # 가장 흔한 사물은 그 사물이다
        if short == 'mode' and not rows:
            _numbers(name, rows, tick, 1)
        return getattr(statistics, short)(rows)
    least = 2 if short in ('stdev', 'variance', 'quantiles', 'correlation', 'covariance', 'linear_regression') else 1
    data = _numbers(name, args[0], tick, least)
    if short in ('correlation', 'covariance', 'linear_regression'):
        other = _numbers(name, args[1], tick, least)
        if len(data) != len(other):
            raise Fault('TYPE', f'{name}: 두 목록의 길이가 다릅니다({len(data)}개, {len(other)}개).')
        result = getattr(statistics, short)([float(x) for x in data], [float(x) for x in other])
        return {'slope': _out(result.slope), 'intercept': _out(result.intercept)} if short == 'linear_regression' \
            else _out(result)
    if short == 'quantiles':
        n = 4 if len(args) < 2 or args[1] is None else _whole(args[1], 'n')
        method = 'exclusive' if len(args) < 3 or args[2] is None else args[2]
        if n < 1 or method not in ('exclusive', 'inclusive'):
            raise Fault('TYPE', 'quantiles의 n은 1 이상, method는 "exclusive" 또는 "inclusive"입니다.')
        for _ in range(n):
            tick()
        return [_out(x) for x in statistics.quantiles(data, n=n, method=method)]
    return _out(getattr(statistics, short)(data))


_BIG = 10000


def _bounded(value):
    """글자로 옮길 수 있는 크기의 정수만 낸다(파이썬의 정수 글자 한도 4,300자리 안)."""
    if isinstance(value, int) and value.bit_length() > 14000:
        raise Fault('ARITHMETIC_BUDGET', '결과가 4,200자리를 넘는 큰 수입니다.', kind='budget')
    return value


def _math(name, args, tick):
    short = name.partition('.')[2]
    if short == 'prod':
        result = 1
        for value in _numbers(name, args[0], tick):
            result = _bounded(result * value)
        return _out(result)
    if short in ('factorial', 'comb', 'perm', 'gcd', 'lcm'):
        whole = [_whole(a, name) for a in args]
        if short in ('factorial', 'comb', 'perm') and max(whole) > _BIG:
            raise Fault('ARITHMETIC_BUDGET', f'{name}의 인자는 {_BIG}까지입니다.', kind='budget')
        return _bounded(getattr(math, short)(*whole))
    numbers = [_scalar(a) for a in args]
    if short in ('floor', 'ceil', 'trunc'):
        return getattr(math, short)(numbers[0])
    return _out(getattr(math, short)(*(float(n) for n in numbers)))


def _match(found):
    return None if found is None else {'text': found.group(0), 'start': found.start(), 'end': found.end(),
                                       'groups': list(found.groups()), 'named': found.groupdict()}


MATCH_FIELDS = frozenset(('text', 'start', 'end', 'groups', 'named'))


def is_match(value):
    """정규식이 맞은 자리 — re.search 류의 결과와 find_all 의 행이 같은 모양이다."""
    return isinstance(value, dict) and not isinstance(value, (Thing, NounValue)) and MATCH_FIELDS <= value.keys()


def match_group(found, key):
    """`$m.group(1)` 과 `$m[1]` 이 함께 쓰는 묶음 꺼내기. 0 은 맞은 글 전체, 맞지 않은 선택 묶음은 null."""
    if isinstance(key, str):
        if key in found['named']:
            return found['named'][key]
    else:
        key = _whole(key, '묶음 번호')
        if key == 0:
            return found['text']
        if 0 < key <= len(found['groups']):
            return found['groups'][key - 1]
    raise Fault('INDEX', f'정규식에 그런 묶음이 없습니다: {key}. 묶음은 {len(found["groups"])}개입니다.')


def _re(name, args, tick):
    short = name.partition('.')[2]
    from common.expression_functions import text
    if short == 'escape':
        return re.escape(normalized_text(text(args[0])))
    size = 3 if short == 'sub' else 2
    texts = [normalized_text(text(a)) for a in args[:size]]
    rest = [0 if a is None else _whole(a, name) for a in args[size:]]
    limit = rest.pop(0) if short in ('sub', 'split') and rest else 0
    flags = rest[0] if rest else 0
    if flags & ~int(re.I | re.M | re.S) or flags < 0:
        raise Fault('PATTERN', 'flags에는 re.I, re.M, re.S만 씁니다. 함께 쓰려면 정규식 앞에 (?im)처럼 적으세요.')
    pattern, source = re.compile(texts[0], flags), texts[-1]
    if short in ('search', 'match', 'fullmatch'):
        return _match(getattr(pattern, short)(source))
    found = []
    for one in pattern.finditer(source):
        tick()
        found.append(one)
    if short == 'finditer':
        return [_match(one) for one in found]
    if short == 'findall':
        return [list(x) if isinstance(x, tuple) else x for x in pattern.findall(source)]
    if short == 'split':
        return pattern.split(source, limit)
    # 바꿀 글이 되짚는 묶음까지 셈해 먼저 크기를 본다.
    if len(found) * len(texts[1]) + (texts[1].count('\\') + 1) * len(source) > 50_000_000:
        raise Fault('TEXT_BUDGET', 're.sub의 결과가 너무 큽니다.')
    return pattern.sub(texts[1], source, count=limit)


def _itertools(name, args, tick, callback):
    short = name.partition('.')[2]
    if short == 'chain.from_iterable':
        args, short = _rows(args[0], tick), 'chain'
    if short in ('chain', 'product'):
        lists = [_rows(a, tick) for a in args]
        return [x for one in lists for x in one] if short == 'chain' else _lists(itertools.product(*lists), tick)
    rows = _rows(args[0], tick)
    if short == 'pairwise':
        return _lists(zip(rows, rows[1:]), tick)
    if short in ('combinations', 'permutations'):
        size = len(rows) if len(args) < 2 or args[1] is None else _whole(args[1], name)
        if size < 0:
            raise Fault('INTEGER_REQUIRED', f'{name}: 고를 개수는 0 이상입니다.')
        return _lists(getattr(itertools, short)(rows, size), tick)
    step = args[1] if len(args) > 1 else None
    if short == 'accumulate':
        from common.expression_ops import binary
        initial = args[2] if len(args) > 2 else None
        out = [] if initial is None else [initial]
        for row in rows:
            tick()
            out.append(row if not out else binary('+', out[-1], row) if step is None else callback(step, out[-1], row))
        return out
    out = []
    for row in rows:
        tick()
        key = row if step is None else callback(step, row)
        if out and values_equal(out[-1][0], key):
            out[-1][1].append(row)
        else:
            out.append([key, [row]])
    return out


def _moment(value, name):
    from common.expression_functions import _moment as read
    return read(value, name)


def _shown(moment, date_only):
    return moment.date().isoformat() if date_only else str(moment)


def _datetime(name, args):
    from common.expression_functions import text
    if name in ('datetime.date', 'datetime.datetime'):
        return str(getattr(datetime, name.partition('.')[2])(*(_whole(a, name) for a in args)))
    if name == 'datetime.datetime.strptime':
        return str(datetime.datetime.strptime(text(args[0]), text(args[1])))
    kind = datetime.date if name.startswith('datetime.date.') else datetime.datetime
    return str(kind.fromisoformat(text(args[0])))


def _method(name, args, tick):
    first = args[0]
    if name == '.most_common':
        if not isinstance(first, dict) or isinstance(first, (Thing, NounValue)):
            raise Fault('METHOD_RECEIVER', '.most_common(…)은 collections.Counter(…)의 메서드입니다.')
        counts = _numbers(name, list(first.values()), tick)
        rows = sorted(zip(first, counts), key=lambda row: row[1], reverse=True)
        limit = None if len(args) < 2 or args[1] is None else max(0, _whole(args[1], '개수'))
        return [list(row) for row in rows[:limit]]
    if name in ('.group', '.groups', '.groupdict', '.start', '.end'):
        if first is None:
            raise Fault('NO_MATCH', '정규식에 맞는 곳이 없습니다(null). $m == null인지 먼저 물으세요.')
        if not is_match(first):
            raise Fault('METHOD_RECEIVER', f'{name}(…)은 re.search·match·fullmatch·finditer 결과의 메서드입니다.')
        if name != '.group':
            return first[{'.groups': 'groups', '.groupdict': 'named'}.get(name, name[1:])]
        return match_group(first, args[1] if len(args) > 1 else 0)
    moment, date_only = _moment(first, name[1:])
    if name == '.strftime':
        from common.expression_functions import text
        shape = text(args[1])
        if '%s' in shape.replace('%%', ''):
            raise Fault('DATE_FORMAT', '%s는 이 컴퓨터의 시간대에 따라 달라집니다. 다른 서식을 쓰세요.')
        return re.sub(r'%[-:]?[A-Za-z%]', lambda one: moment.strftime(one[0]), shape)
    if name == '.isoformat':
        return moment.date().isoformat() if date_only else moment.isoformat()
    if name == '.date':
        return moment.date().isoformat()
    result = getattr(moment, name[1:])()
    return list(result) if name == '.isocalendar' else result


def call(name, args, tick, callback=None):
    module = name.partition('.')[0]
    try:
        if not module:
            return _method(name, args, tick)
        if module == 'statistics':
            return _statistics(name, args, tick)
        if module == 'math':
            return _math(name, args, tick)
        if module == 're':
            return _re(name, args, tick)
        if module == 'itertools':
            return _itertools(name, args, tick, callback)
        if module == 'datetime':
            return _datetime(name, args)
        rows = _hashable(name, _rows(args[0], tick))
        if isinstance(args[0], dict) and not isinstance(args[0], NounValue):
            return dict(args[0])
        for index, row in enumerate(rows):
            if not isinstance(row, str):
                raise Fault('TEXT_REQUIRED', '레코드의 키는 글자입니다. 글자로 바꿔 세세요: '
                                             'collections.Counter([str(x) for x in $목록])', details={'list_index': index})
        return dict(collections.Counter(rows))
    except re.error as exc:
        raise Fault('PATTERN', f'{name}: 정규식을 읽을 수 없습니다: {str(exc)[:120]}.',
                    details={'pattern': str(args[0])[:120]}) from exc
    except statistics.StatisticsError as exc:
        raise Fault('STATISTICS', f'{name}: 이 값들로는 구할 수 없습니다({exc}).') from exc
    except (ValueError, OverflowError, ArithmeticError, RecursionError) as exc:
        raise Fault('MODULE_VALUE', f'{name}: 이 값으로는 계산할 수 없습니다({str(exc)[:160]}).') from exc


def result_type(compiler, node, name, types, fallback, apply):
    """콜백이 순수한지 보고, 원소의 형을 아는 만큼 넘긴다."""
    from ibl_v2_types import Type, UNKNOWN, NEVER, alternatives, join
    item = (types[0].item or UNKNOWN) if types and types[0].kind == 'List' else UNKNOWN
    called = len(types) > 1 and types[1].kind == 'Callable'
    if name == 'itertools.groupby':
        if called:
            apply(node.data['args'][1], types[1], [item])
        return Type('List', item=Type('List', item=UNKNOWN))
    if name == 'itertools.accumulate' and called:
        apply(node.data['args'][1], types[1], [UNKNOWN, item])
    if name in ('itertools.pairwise', 'itertools.combinations', 'itertools.permutations'):
        return Type('List', item=Type('List', item=item))
    if name == 'itertools.chain' and all(t.kind == 'List' for t in types):
        result = NEVER
        for typ in types:
            for one in alternatives(typ.item or UNKNOWN):
                result = join(result, one)
        return Type('List', item=result)
    return fallback
