"""순수 계산 모음 — statistics·collections·itertools·math·re·datetime(2026-12-23 언어 개정 2단계).

같은 식을 진짜 파이썬과 함께 계산해 견준다. 허용되는 결과는 같은 값과 이유 있는 거절뿐이다.
"""
import boot_paths  # noqa: F401
import collections
import datetime
import itertools
import math
import re
import statistics

import pytest

from common.expression_ir import Fault
from common.expression_modules import CONTRACTS, CONSTANTS, MODULES
from test_ibl_python_notation import plain, run

LIBRARY = {'statistics': statistics, 'collections': collections, 'itertools': itertools, 'math': math, 're': re,
           'datetime': datetime}
VALUES = {'xs': [7, 1, 3, 3, 12], 'ys': [2, 9, 4, 4, 1], 'h': [1.5, 2.25, 8.75], 'one': [5], 'e': [],
          'w': ['b', 'a', 'b', 'c', 'a', 'b'], 's': 'tel 010-1234, 02-555 / Kim', 'k': 7,
          'd': '2026-12-23', 'days': ['2026-01-01', '2026-01-08', '2026-01-20'], 'p': [['x', 1], ['x', 2], ['y', 3]]}


def python_value(expression):
    value = eval(re.sub(r'\$(?=[a-z])', '', expression), {**VALUES, **LIBRARY})
    return plain(settle(value))


def settle(value):
    """묶음·날짜를 IBL 이 나르는 모양으로 — 튜플은 목록, 날짜는 글자, 회귀는 레코드."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return str(value)
    if isinstance(value, statistics.LinearRegression):
        return value._asdict()
    if isinstance(value, re.Match):
        return {'text': value[0], 'start': value.start(), 'end': value.end(), 'groups': list(value.groups()),
                'named': value.groupdict()}
    if isinstance(value, dict):
        return {k: settle(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)) or hasattr(value, '__next__'):
        return [settle(v) for v in value]
    return value


SAME = r'''
statistics.mean($xs)
statistics.mean([1, 3])
statistics.fmean($h)
statistics.median($xs)
statistics.median($h)
statistics.median([1, 2])
statistics.median_low($xs)
statistics.median_high([1, 2, 3, 4])
statistics.mode($w)
statistics.multimode(["a","b"])
statistics.multimode($e)
statistics.stdev($xs)
statistics.pstdev($h)
statistics.variance($xs)
statistics.pvariance($xs)
statistics.quantiles($xs)
statistics.quantiles($xs, n=10)
statistics.quantiles($xs, n=4, method="inclusive")
statistics.correlation($xs, $ys)
statistics.covariance($xs, $ys)
statistics.linear_regression($xs, $ys)
statistics.linear_regression($xs, $ys).slope
collections.Counter($w)
collections.Counter($w).most_common()
collections.Counter($w).most_common(2)
collections.Counter($w).most_common(1)[0][0]
collections.Counter("hello")
collections.Counter($w)["a"]
collections.Counter($w).get("z", 0)
[f"{k}{n}" for k, n in collections.Counter($w).most_common()]
collections.Counter([x for x in $w if x != "a"])
itertools.pairwise($xs)
itertools.pairwise($one)
[b - a for a, b in itertools.pairwise(sorted($xs))]
itertools.accumulate($xs)
itertools.accumulate($xs, lambda a, b: a * b)
itertools.accumulate($xs, max)
itertools.accumulate($xs, initial=10)
itertools.accumulate($e)
itertools.accumulate(["a","b"])
itertools.chain($xs, $ys)
itertools.chain.from_iterable([$xs, $ys])
itertools.product([1,2], "ab")
itertools.product($e, [1])
itertools.combinations($w[0:4], 2)
itertools.combinations([1,2], 3)
itertools.permutations([1,2,3])
itertools.permutations([1,2,3], 2)
itertools.groupby([1,1,2,1])
itertools.groupby($p, key=lambda r: r[0])
[[k, len(list(g))] for k, g in itertools.groupby("aab")]
math.floor(3.7)
math.floor(-3.2)
math.ceil(3.2)
math.trunc(-3.7)
math.floor($k / 2)
math.sqrt(16)
math.sqrt(2)
math.log(10)
math.log(8, 2)
math.log10(1000)
math.log2(8)
math.exp(1)
math.prod($xs)
math.prod($h)
math.prod($e)
math.pi
math.sin(math.pi / 6)
math.atan2(1, 2)
math.degrees(math.radians(30))
math.hypot(3, 4)
math.pow(2, 10)
math.gcd(12, 18)
math.lcm(4, 6)
math.comb(5, 2)
math.perm(5, 2)
math.factorial(5)
math.fabs(-2.5)
map(math.floor, $h)
[math.ceil(x) for x in $h]
sorted($h, key=math.floor)
2 * math.pi * 3
f"{math.floor($k / 2)}개"
f"{statistics.mean($h):.2f}"
f"{math.pi:.3f}"
re.findall(r"\d+", $s)
re.findall(r"(\d+)-(\d+)", $s)
re.findall(r"(\d+)-", $s)
re.findall(r"kim", $s, re.I)
re.findall("KIM", $s, flags=re.IGNORECASE)
re.findall("x*", "ab")
re.sub(r"\d", "#", $s)
re.sub(r"\d", "#", $s, count=2)
re.sub(r"(\d+)-(\d+)", r"\2/\1", $s)
re.sub("\\s+", " ", "a  b   c")
re.split(r"[,/]\s*", $s)
re.split(r"(,)", $s)
re.split(",", "a,b,c", maxsplit=1)
re.search(r"(\d+)-(\d+)", $s)
re.search(r"(\d+)-(\d+)", $s).group(1)
re.search(r"(\d+)-(\d+)", $s).group()
re.search(r"(?P<area>\d+)-", $s).group("area")
re.search(r"(\d+)-(\d+)", $s)[1]
re.search(r"(\d+)-(\d+)", $s)[0]
re.search(r"(\d+)-(\d+)(x)?", $s)[3]
re.search(r"(?P<area>\d+)-", $s)["area"]
[m[0] for m in re.finditer(r"\d+", $s)]
re.search(r"(\d+)-(\d+)", $s).groups()
re.search(r"(?P<area>\d+)-", $s).groupdict()
re.search(r"\d+", $s).start()
re.search(r"\d+", $s).end()
re.search(r"\d+", $s).span()
re.search("없음", $s)
re.search("없음", $s) is None
re.match("tel", $s).group(0)
re.match("010", $s)
re.fullmatch(r"\d{4}", "2026") is not None
re.finditer(r"\d+", $s)
[m.group() for m in re.finditer(r"\d+", $s)]
[m.start() for m in re.finditer(r"\d+", $s)]
re.escape("a.b")
datetime.date(2026, 1, 5)
datetime.datetime(2026, 1, 5, 9, 30)
datetime.date.fromisoformat($d)
datetime.date.fromisoformat($d).weekday()
datetime.date.fromisoformat($d).isoweekday()
datetime.date.fromisoformat($d).isocalendar()[1]
datetime.date.fromisoformat($d).strftime("%Y/%m/%d")
datetime.date.fromisoformat($d).strftime("%m월 %d일 %a 100%%")
datetime.date.fromisoformat($d).isoformat()
datetime.datetime.strptime("23/12/2026", "%d/%m/%Y")
datetime.datetime.strptime("23/12/2026", "%d/%m/%Y").date()
datetime.datetime.strptime("2026-12-23 07:05", "%Y-%m-%d %H:%M").strftime("%H시 %M분")
datetime.datetime.strptime("2026-12-23 07:05", "%Y-%m-%d %H:%M").isoformat()
datetime.datetime.fromisoformat("2026-12-23T07:05:00").weekday()
str(datetime.datetime.fromisoformat("2026-12-23T07:05:00"))
"월화수목금토일"[datetime.date.fromisoformat($d).weekday()]
[datetime.date.fromisoformat(x).weekday() for x in $days]
'''.strip().split('\n')


@pytest.mark.parametrize('expression', SAME)
def test_same_value_as_python(expression):
    result = run('return ' + expression, VALUES)
    assert result['success'], result
    assert plain(result['value']) == python_value(expression)


def test_every_name_is_compared_with_python():
    used = '\n'.join(SAME)
    missing = [n for n in [*CONTRACTS, *(c for c in CONSTANTS if c != 'math.e')]
               if not re.search(re.escape(n) + r'\b', used)]
    assert set(missing) <= {'math.log', 'math.cos', 'math.tan', 'math.asin', 'math.acos', 'math.atan', 'math.tau',
                            're.M', 're.MULTILINE', 're.S', 're.DOTALL'}


@pytest.mark.parametrize('expression, code, words', [
    ('statistics.mean($e)', 'TOO_FEW', '1개 이상'),
    ('statistics.stdev($one)', 'TOO_FEW', '2개 이상'),
    ('statistics.mean([1, null])', 'NUMBER_REQUIRED', '2번째'),
    ('statistics.mean(["1", "2"])', 'NUMBER_REQUIRED', 'number(x)'),
    ('statistics.correlation($xs, [1, 2])', 'TYPE', '길이'),
    ('statistics.correlation([1, 1], [1, 2])', 'STATISTICS', '구할 수 없습니다'),
    ('statistics.geomean($xs)', None, 'statistics에서 되는 것'),
    ('collections.Counter([1, 2])', 'TEXT_REQUIRED', 'str(x)'),
    ('collections.Counter($p)', 'TYPE', 'itertools.groupby(sorted('),
    ('collections.defaultdict(0)', None, '.get(키, 0)'),
    ('math.sqrt(-1)', 'MODULE_VALUE', 'math.sqrt'),
    ('math.log(0)', 'MODULE_VALUE', 'math.log'),
    ('math.exp(100000)', 'MODULE_VALUE', 'math.exp'),
    ('math.factorial(100000)', 'ARITHMETIC_BUDGET', '10000'),
    ('math.factorial(3000)', 'ARITHMETIC_BUDGET', '4,200자리'),
    ('math.inf', None, '무한대'),
    ('floor(3.5)', 'BUILTIN', 'math.floor(…)'),
    ('Counter($w)', 'BUILTIN', 'collections.Counter(…)'),
    ('median($xs)', 'BUILTIN', 'statistics.median(…)'),
    ('f"{math.flor($k)}개"', None, 'math에서 되는 것'),
    ('$d.year', 'FIELD_TYPE', '[0:4]'),
    ('math(3)', 'BUILTIN', '계산 모음'),
    ('re.findall("(", $s)', 'PATTERN', '정규식'),
    ('re.search("없음", $s).group()', 'NO_MATCH', 'null'),
    ('re.search("tel", $s).group(3)', 'INDEX', '묶음'),
    ('re.compile("a")', None, '그대로'),
    ('datetime.date.today()', None, '[self:time]'),
    ('datetime.datetime.now()', None, '[self:time]'),
    ('datetime.timedelta(days=1)', None, 'date_add'),
    ('datetime.date.fromisoformat("어제")', 'MODULE_VALUE', 'fromisoformat'),
    ('"어제".weekday()', 'DATE_REQUIRED', 'ISO'),
    ('$d.strftime("%s")', 'DATE_FORMAT', '시간대'),
    ('random.random()', 'BUILTIN', '난수'),
    ('json.loads("{}")', None, 'from_json'),
    ('itertools.islice($xs, 2)', None, '$목록[시작:끝]'),
    ('[re for re in $xs]', None, '다른 이름'),
    ('map($xs, lambda math: math)', None, '다른 이름'),
])
def test_refusal_says_why(expression, code, words):
    try:
        result = run('return ' + expression, VALUES)
    except Fault as fault:       # 문법으로 거절한 것
        result = {'success': False, 'error': str(fault), 'code': fault.code}
    assert not result['success']
    assert words in str(result), result
    if code:
        assert result['code'] == code


def test_from_datetime_import_habit():
    assert run('return datetime.strptime("2026/12/23", "%Y/%m/%d").date()')['value'] == '2026-12-23'


@pytest.mark.parametrize('source', [
    'return itertools.product(range(3000), range(3000))', 'return itertools.permutations(range(30))',
    'return itertools.combinations(range(60), 30)', 'return re.sub("a", "b" * 100000, "a" * 100000)'])
def test_large_results_stop_before_they_are_made(source):
    result = run(source)
    assert not result['success'] and ('BUDGET' in result['code'] or 'TIME' in result['code']), result['code']


def test_names_people_already_use_keep_their_meaning():
    values = {'re': {'name': 'x', 'sub': 1}, 'math': {'floor': 2}}
    assert run('return [$re.name, $math.floor, f"${re.name}${math.floor}"]', values)['value'] == ['x', 2, 'x2']
    assert run('return {math: 1, re: 2, date: "d"}')['value'] == {'math': 1, 're': 2, 'date': 'd'}
    assert run('return map($m, ($re)=>$re.sub)', {'m': [values['re']]})['value'] == [1]
    assert run('$m = {start: ($x)=>$x+1}\nreturn $m.start(2)')['value'] == 3


def test_modules_flow_through_pipes_and_functions():
    source = '''[def:평소간격]($날들) {
  $순 = sorted($날들)
  return statistics.median([date_diff(b, a) for a, b in itertools.pairwise($순)])
}
return [fn:평소간격]{날들:$days}'''
    assert plain(run(source, VALUES)['value']) == 9.5
    assert run('return $xs >> statistics.median()', VALUES)['value'] == 3


def test_editor_one_does_not_learn_these_names():
    from common import expression_legacy
    assert not any('.' in name for name in expression_legacy.BUILTINS)
    assert set(MODULES) == {name.split('.')[0] for name in CONTRACTS if name[0] != '.'}
