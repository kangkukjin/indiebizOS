"""계산하는 말은 파이썬에서 통째로 배운다(2026-12-23 언어 개정, 사용자 승인).

정본 설계 = docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md. 같은 식을 진짜 파이썬과 IBL 에서 계산해
견준다. 허용되는 결과는 셋뿐이다: 같은 값, 이유 있는 거절, 예외 표(DIFFERENT)에 적힌 차이.
"""
import boot_paths  # noqa: F401
from decimal import Decimal
import re

import pytest

from common.expression_ir import Fault, Node
from common.expression_methods import CONTRACTS, METHODS
from common.expression_parser import parse
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

ROWS = [{'name': 'a', 'n': 3, 'ok': True, 'tags': ['x', 'y']}, {'name': 'b', 'n': 1, 'ok': False, 'tags': []},
        {'name': 'c', 'n': 2, 'ok': True, 'tags': ['y']}]


class Row(dict):
    """파이썬 쪽에서도 `r.name` 으로 읽게 한다. 메서드(.get·.items)는 그대로 메서드다."""
    __getattr__ = dict.__getitem__


VALUES = {'f': ROWS, 'xs': [3, 1, 2], 'e': [], 'z': None, 'n': 1234567.891, 'k': 7, 's': '  Hello, World  ',
          'd': {'b': 1, 'a': 2}, 't': 'a,b,,c', 'p': [['x', 1], ['y', 2]]}


def plain(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, range, type({}.keys()), type({}.values()), type({}.items()), map, filter, zip,
                          enumerate, reversed)) or hasattr(value, '__next__'):
        return [plain(v) for v in value]
    return round(float(value), 9) if isinstance(value, (int, float, Decimal)) else value


def run(source, inputs=None):
    plan = compile_program(source, {}, inputs=inputs or {})
    if plan.issues:
        return {'success': False, 'error': str(plan.issues), 'code': plan.issues[0]['code']}
    result = Runtime(plan, inputs=inputs or {}).run()
    if not result['success']:
        result['code'] = (result.get('diagnostic') or {}).get('code')
    return result


def python_value(expression):
    names = {k: [Row(r) for r in v] if k == 'f' else v for k, v in VALUES.items()}
    return plain(eval(re.sub(r'\$(?=[a-z])', '', expression), {**names}))


SAME = r'''
[$x*2 for $x in [1,2,3] if $x>1]
[x*2 for x in $xs]
[x.name for x in $f if x.ok]
[x.name for x in $f if x.ok if x.n > 2]
[y*x for x in [1,2] for y in [3,4]]
[t for r in $f for t in r.tags if r.ok]
[[y*x for y in [1,2]] for x in [3,4]]
[a+b for a, b in [[1,2],[3,4]]]
[[k, v] for k, v in [["a",1]]][0][0]
[i for i in range(3)]
[c for c in "abc"]
[k for k in $d]
[f"{k}={v}" for k, v in $d.items()]
[f"{x.name}:{x.n:03d}" for x in $f]
[f"{r.name}{t}" for r in $f for t in r.tags]
[[f"{x}{y}" for y in "ab"] for x in "cd"]
[len(x.tags) for x in $f]
[x for x in []]
{x.name: x.n for x in $f}
{x.name: x.n for x in $f if x.ok}
{k: v+1 for k, v in $d.items()}
{f"k{x}": x for x in $xs}
{$t: 1}
{$f[0].name: 1, "z": 2}
{**$d, $t: 1, "b": 5}
{"b": 1, **{"b": 2}, f"b{$k}": 3}
[{r.name: r.n} for r in $f]
sum(x.n for x in $f)
sum(x.n for x in $f if x.ok)
any(x.n > 2 for x in $f)
all(x.n > 2 for x in $f)
",".join(x.name for x in $f)
max(x.n for x in $f)
sorted(x.name for x in $f)
1 < 2 < 3
1 < 2 > 1
1 < 2 == 2
3 > $k > 1
1 < 2 == True
1 < $k <= 7 < 9
1 < len($xs) < 5
1 < len($xs) + 1 < 4
(1 < 2) == True
1 == 1 == 1
5 not in $xs
3 not in $xs
not 1 == 2
not 1 in $xs
not True or True
not (1 > 2) and True
$z is None
$z is not None
1 if $k > 3 else 2
"큼" if $k > 100 else "중간" if $k > 5 else "작음"
[1 if x > 1 else 0 for x in $xs]
True
None
[True, False, None]
(lambda x: x + 1)(2)
(lambda x, y: x * y)(2, 3)
(lambda: 5)()
sorted($f, key=lambda r: r.n)[0].name
sorted($f, key=lambda r: r.n, reverse=True)[0].name
sorted($xs, reverse=True)
sorted($xs)
sorted(["bb","a","ccc"], key=len)
max($f, key=lambda r: r.n).name
min($f, key=lambda r: r.n).name
max(["aa","b"], key=len)
max([[1,"a"],[1,"b"]], key=lambda r: r[0])[1]
map(lambda x: x * 2, $xs)
filter(lambda x: x > 1, $xs)
map(len, ["a", "bb"])
f"{$k}개"
f"{$k:,.0f}"
f"{$n:,.1f}"
f"{$n:,.2f}"
f"{$k:05d}|{$k:>5}|{$k:<5}|{$k:^5}"
f"{$k / 100:.1%}"
f"{$t[0]:>5}|{$t:*^9}"
f"{$k / 2:.2f}"
f"{$k:.3f}{$k}"
f"{len($xs)}건"
f"{$d['a']}"
f"{$k if $k > 3 else 0}"
f"{{{$k}}}"
f'{{"a": {$k}}}'
f"{{x}} {$k}"
f"{$n:e}"
f"{$n:.3g}"
f"{$k + 5:x}"
f"{$xs[0]}-{$xs[-1]}"
[*$xs, 4]
[0, *$xs, *[9], 5]
[*"ab"]
"-" * 5
3 * "ab"
[0] * 3
1_000
0x10
1_0.5
r"\d+\n"
r'\\'
(1
 + 2)
[1,
 2
]
(1 +
 2) * 3
{"a": 1
 + 2, "b": 3}
sum([1,
  2])
"b" in "abc"
"B" in "abc"
"" in "abc"
"z" not in "abc"
"a" in $d
"z" in $d
"z" not in $d
str(5)
str("a")
int(3.9)
int(-3.9)
int("12")
int(" 12 ")
int("1_000")
float("2.5")
float(3)
range(3)
range(1, 4)
range(5, 0, -2)
reversed([1,2,3])
reversed("abc")
list("abc")
list($d)
list(range(2))
dict([["a", 1]])
dict($d)
enumerate(["a"], start=1)
enumerate(["a"], 1)
sum([1,2], start=10)
sum([1,2], 10)
round(3.14159, ndigits=2)
"a-b".split("-")
$t.split(",")
$t.split(",", 1)
$t.split(sep=",", maxsplit=2)
$s.split()
$s.strip()
$s.lstrip()
$s.rstrip()
"xxaxx".strip("x")
$s.lower()
$s.upper()
"hello world".title()
"hello".capitalize()
"Hello".casefold()
"Hello".swapcase()
"a.b.c".rsplit(".", 1)
$t.rsplit(sep=",", maxsplit=1)
$s.rsplit()
"a=b=c".partition("=")
"a=b=c".rpartition("=")
"abc".partition("x")
"a-b-a".rfind("a")
"abc".rfind("z")
"abc".islower()
"Abc".isupper()
"ABC".isupper()
$t.replace(",", ";")
$t.replace(",", ";", 1)
", ".join(["a","b"])
"".join([])
"abc".startswith("ab")
"abc".endswith("ab")
"a\nb\n".splitlines()
"abcabc".count("b")
[1,2,1].count(1)
["a","b"].index("b")
"abc".index("c")
"abc".find("z")
"abc".find("b")
"12".isdigit()
"1a".isdigit()
"ab".isalpha()
"7".zfill(3)
"a".ljust(3) + "|"
"a".rjust(3, "*")
"foobar".removeprefix("foo")
"foobar".removesuffix("bar")
$d.get("a")
$d.get("zz")
$d.get("zz", 5)
$d.items()
$d.keys()
$d.values()
$f[0].tags.count("x")
$s.strip().split(", ")[1].lower()
[*$d.items()][0]
-2 ** 2
2 ** -1
7 // -2
-7 % 3
1 if [] == [] else 2
'''
SAME = [line for line in re.split(r'\n(?![ \]])', SAME.strip('\n'))]


@pytest.mark.parametrize('expression', SAME)
def test_same_value_as_python(expression):
    result = run('return ' + expression, VALUES)
    assert result['success'], result.get('error')
    assert plain(result['value']) == python_value(expression)


# 예외 표 — 받지만 파이썬과 다른 것 전부(명세 ibl.md 와 같은 표). 앞은 IBL 의 값, 뒤는 파이썬의 값.
DIFFERENT = {
    '"1" == 1': (True, False),
    '"3" * 2': (6, '33'),
    '1 in ["1"]': (True, False),
    'sorted(["b","a","B"])': (['a', 'b', 'B'], ['B', 'a', 'b']),
    '0.1 + 0.2 == 0.3': (True, False),
    'round(2.675, 2)': (2.68, 2.67),
    'f"{$k * 0 + 2.675:.2f}"': ('2.68', '2.67'),
    'f"{1 + 1}"': ('{1 + 1}', '2'),
    'str(4 / 2)': ('2', '2.0'),
    'f"{$k > 3}"': ('true', 'True'),
    'f"{k}"': ('{k}', '7'), '{t: 1}': ({'t': 1}, {'a,b,,c': 1}),
}


@pytest.mark.parametrize('expression', DIFFERENT)
def test_documented_differences_are_exactly_these(expression):
    ours, theirs = DIFFERENT[expression]
    result = run('return ' + expression, VALUES)
    assert result['success'], result
    assert plain(result['value']) == ours
    assert python_value(expression) == theirs


PROGRAMS = [
    ('$t=0\nfor $x in $xs { $t += $x }\nreturn $t', 't=0\nfor x in xs: t+=x\nreturn t'),
    ('$t=0\nfor x in $xs { $t += x * 2 }\nreturn $t', 't=0\nfor x in xs: t+=x*2\nreturn t'),
    ('$o=[]\nfor i, x in enumerate($xs) { $o += [i * x] }\nreturn $o',
     'o=[]\nfor i,x in enumerate(xs): o+=[i*x]\nreturn o'),
    ('$o=[]\nfor $i in range(3) { for $j in range(2) { $o += [$i*10+$j] } }\nreturn $o',
     'o=[]\nfor i in range(3):\n  for j in range(2): o+=[i*10+j]\nreturn o'),
    ('$o=[]\nfor k, v in $d.items() { $o += [f"{k}={v}"] }\nreturn $o',
     'o=[]\nfor k,v in d.items(): o+=[f"{k}={v}"]\nreturn o'),
    ('$o=[]\nfor k in $d { $o += [k] }\nreturn $o', 'o=[]\nfor k in d: o+=[k]\nreturn o'),
    ('$o=""\nfor $c in "abc" { $o = $c + $o }\nreturn $o', 'o=""\nfor c in "abc": o=c+o\nreturn o'),
    ('$i=0\nwhile $i < 5 { $i += 2 }\nreturn $i', 'i=0\nwhile i<5: i+=2\nreturn i'),
    ('$i=9\n$o=[]\nfor $x in $xs { $o += [$i] }\nreturn $o', 'i=9\no=[]\nfor x in xs: o+=[i]\nreturn o'),
    ('$i=9\nfor $i in [1,2] { $k = $i }\nreturn $i', 'i=9\nfor i in [1,2]: k=i\nreturn i'),
    ('$o=[]\nfor $x in $xs { $i = 0; while $i < $x { $i += 1 }; $o += [$i] }\nreturn $o',
     'o=[]\nfor x in xs:\n  i=0\n  while i<x: i+=1\n  o+=[i]\nreturn o'),
    ('$n=27;$c=0\nwhile $n != 1 { $n = $n // 2 if $n % 2 == 0 else 3*$n+1; $c += 1 }\nreturn $c',
     'n=27;c=0\nwhile n!=1:\n  n = n//2 if n%2==0 else 3*n+1; c+=1\nreturn c'),
    ('for x in $f { if x.n < 3 { return x.name } }\nreturn "없음"', 'for x in f:\n  if x.n<3: return x.name\nreturn "없음"'),
    ('if $k > 10 { return "큼" }\nelif $k > 5 { return "중간" }\nelse { return "작음" }',
     'if k>10: return "큼"\nelif k>5: return "중간"\nelse: return "작음"'),
    ('if not $xs == [] { $a = 1 } else { $a = 2 }\nreturn $a', 'if not xs==[]: a=1\nelse: a=2\nreturn a'),
    ('$a, $b = 1, 2\n$a, $b = $b, $a\nreturn [$a, $b]', 'a,b=1,2\na,b=b,a\nreturn [a,b]'),
    ('[$a, $b] = $p\nreturn $b', '[a,b]=p\nreturn b'),
    ('$a, $b = "x-y".split("-")\nreturn $b', 'a,b="x-y".split("-")\nreturn b'),
    ('$a, $b = 0, 1\nfor $n in range(10) { $a, $b = $b, $a + $b }\nreturn $a',
     'a,b=0,1\nfor n in range(10): a,b=b,a+b\nreturn a'),
    ('$a=10;$a -= 1;$a *= 2;$a //= 4;$a **= 2;$a %= 7;$a /= 2\nreturn $a',
     'a=10;a-=1;a*=2;a//=4;a**=2;a%=7;a/=2\nreturn a'),
    ('$c={}\nfor x in "abca" { $c = {**$c, **{y: $c.get(y, 0) + 1 for y in [x]}} }\nreturn $c',
     'c={}\nfor x in "abca": c={**c, **{y: c.get(y,0)+1 for y in [x]}}\nreturn c'),
    ('$g=lambda a, b: a + b\nreturn $g(1, 2)', 'g=lambda a,b: a+b\nreturn g(1,2)'),
    ('$o={}\nfor k, v in $d.items() { $o = {**$o, $k: v} }\nreturn $o', 'o={}\nfor k,v in d.items(): o={**o, k: v}\nreturn o'),
    ('$o={}\nfor r in $f { $o = {**$o, r.name: r.n} }\nreturn $o', 'o={}\nfor r in f: o[r.name]=r.n\nreturn o'),
    ('$k="a"\nreturn {"a": 1, $k: 2}', 'k="a"\nreturn {"a": 1, k: 2}'),
    ('for $x in [] { $t = 1 }\nreturn 5', 'for x in []: t=1\nreturn 5'),
    ('$s=0\nfor $x in $xs { if $x == 1 { $s += 100 } else { $s += $x } }\nreturn $s',
     's=0\nfor x in xs:\n  if x==1: s+=100\n  else: s+=x\nreturn s'),
]


@pytest.mark.parametrize('ours,theirs', PROGRAMS)
def test_same_statements_as_python(ours, theirs):
    names = {k: [Row(r) for r in v] if k == 'f' else v for k, v in VALUES.items()}
    scope = {}
    exec('def go(' + ','.join(names) + '):\n ' + theirs.replace('\n', '\n '), scope)
    result = run(ours, VALUES)
    assert result['success'], result.get('error')
    assert plain(result['value']) == plain(scope['go'](**names))


@pytest.mark.parametrize('source,message', [
    ('if $e { return 1 }', '빈 값은 거짓이 아닙니다'),
    ('return not $e', '빈 값은 거짓이 아닙니다'),
    ('return $z or 5', '빈 값은 거짓이 아닙니다'),
    ('x = 1', r'\$를 붙입니다'), ('a, b = 1, 2', r'\$를 붙입니다'), ('x += 1', r'\$를 붙입니다'),
    ('$d["a"] = 1', '일부만 바꾸는 대입'), ('$d.a = 1', '일부만 바꾸는 대입'),
    ('$xs.append(4)', r'\$목록 \+= \[값\]'), ('$xs.sort()', r'sorted\('),
    ('for $x in $xs:\n  $x', '중괄호'), ('if $k > 1:\n  $x', '중괄호'),
    ('while true { break }', 'break'), ('for $x in $xs { continue }', 'continue'),
    ('import math', 'self:script'), ('def f(x): return x', r'\[def:이름\]'), ('class A: pass', 'class'),
    ('try: x', r'\[try\]'), ('print("a")', 'return으로'),
    ('return "a" "b"', '이어지지 않습니다'), ('return ["a" "b"]', '이어지지 않습니다'),
    ('return set([1])', 'unique'), ('return {1, 2}', '따옴표'), ('return {x for x in $xs}', 'unique'),
    ('return (1, 2)', '튜플은 없습니다'), ('return tuple([1])', '튜플은 없습니다'), ('return bool(1)', '물어서'),
    ('return $k is 7', '==로 비교'), ('return max($e, default=0)', r'len\(\$목록\) == 0'),
    ('return sorted($xs, foo=1)', '쓸 수 없는 인자'), ('return len(x=1)', '이름 붙인 인자를 받지 않습니다'),
    ('return f"{$k:zz}"', '서식을 읽을 수 없습니다'), ('return f"{$k!r}"', '식 하나만'),
    ('return f"{{ {x} {$k}"', '중괄호 글자를 모두'),
    ('$a, $b = 1, 2, 3', '왼쪽 이름은 2개인데 값은 3개'), ('$a, $b = $xs', '2개인데 값은 3개'),
    ('return [a for a, b in [[1,2,3]]]', '2개인데 값은 3개'),
    ('return [$x for $x, $x in $p]', '겹칩니다'),
    ('return int("3.9")', '정수로 읽을 수 없습니다'), ('return int("1,000")', r'number\('),
    ('return "abc".index("z")', '먼저 물으세요'), ('return [1].index(9)', '먼저 물으세요'),
    ('return [{k: v} for k, v in $d.items()]', '글자인지 값인지'), ('return map($xs, lambda x: {x: 1})', '글자인지 값인지'),
    ('for x in $xs { return {x: 1} }', '글자인지 값인지'), ('return {$k: 1}', '말없이 글자로 바꾸지 않습니다'),
    ('return {x: 1 for x in [1,1]}', '말없이 글자로 바꾸지 않습니다'), ('return {x: 1 for x in ["a","a"]}', '중복 키'),
    ('return 1 if $k > 1', 'else가 필요'), ('return $xs >> .split(",")', '식을 읽을 수 없습니다'),
    ('return $t >> $t.split(",")', '메서드 대신 함수'), ('return 1 in "123"', 'Text'),
    ('for $x in $xs { $y = $x }\nreturn $y', '정의되지 않은 값'),
    ('[repeat:2] { for $i in $xs { $x = $i } }', '반복 차례'),
    ('return [[self:time]{} for x in $xs]', '순수'),
    ('return 1 & 3', '돌릴 것이 없는 값끼리는 쓰지 않습니다'), ('return ($k > 1) & ($k < 9)', '둘 다 참인지는 and'),
    ('return $k > 1 & $k < 9', '둘 다 참인지는 and'), ('return $ok & ($k > 1)', r'\[a, b\]'), ('return $k & 1', '비트 연산은 없습니다'),
])
def test_refusals_say_why_and_what_to_write(source, message):
    try:
        result = run(source, VALUES)
    except Fault as fault:
        result = {'success': False, 'error': str(fault)}
    assert not result['success'], result
    assert re.search(message, str(result)), result


@pytest.mark.parametrize('source,expected', [
    # 이미 쓰던 뜻이 그대로다.
    ('$r={f:($x)=>$x+1};return $r.f(1)', 2),
    ('$r={split:($x)=>$x+1};return $r.split(1)', 2),
    ('$r={get:($x)=>$x*3,items:[7]};return [$r.get(2), $r.items[0], len($r.items())]', [6, 7, 2]),
    ('return (1<2)!=(2<3)', False),
    ('return "a" in ["a"] ? 1 : 2', 1),
    ('return f"{x} {a:1} {{y}} ${1+1}"', '{x} {a:1} {{y}} 2'),
    ('$x=1;return f"a{b{c:{$x}}}"', 'a{b{c:1}}'),
    ('$c="red";return f"a{color:$c}"', 'a{color:$c}'),
    ('return f"{print $1} {$ 5"', '{print $1} {$ 5'),
    ('$n=1234.5;return f"${$n:,.1f}"', '1,234.5'),
    ('$r={"이름":"가"};return f"{$r["이름"]}·${$r["이름"]}"', '가·가'),
    ('$s=[];[repeat:3]{$s=$s+[$i]};return $s', [0, 1, 2]),
    ('$s=[];[repeat:2]{for $x in [5,6]{$s+=[$i*10+$x]}};return $s', [5, 6, 15, 16]),
    ('return [5,6] >> [table:each]{$o=0; for $x in [1,2]{$o+=$it*$x+$i}; return $o}', [15, 20]),
    ('$n=0;[repeat:while:$i<4]{$n=$n+$i};return $n', 6),
    ('return map([1,2],($i)=>$i+1)', [2, 3]),
    ('return map([1,2],($it)=>$it+1)', [2, 3]),
    ('$i=5;[repeat:2]{$x=$i};return $i', 5),
    ('return map([1],($x)=>{x:$x})', [{'x': 1}]), ('return [{"x": x, y: 1} for x in [1]]', [{'x': 1, 'y': 1}]),
    ('[if:true]{$a=1}else{$a=2};return $a', 1),
    ('[if:false]{$a=1}\n[else]{$a=2}\nreturn $a', 2),
    ('return [3,1,2] >> sorted(key=lambda x: 0-x)', [3, 2, 1]),
    ('[noun:수]():{뜻:"시험"} { return [thing("수","1"),thing("수","2")] }\n$n=0\nfor $x in [noun:수] { $n += 1 }\nreturn $n', 2),
])
def test_existing_meaning_is_kept(source, expected):
    result = run(source)
    assert result['success'], result.get('error')
    assert plain(result['value']) == expected


def test_middle_of_a_chain_runs_once():
    node = parse('return 1 < len([1]) < 3').data['statements'][0].data['value']
    calls = [n for n in every(node) if n.kind == 'builtin' and n.data['name'] == 'len']
    assert len(calls) == 1


def every(value):
    if isinstance(value, Node):
        yield value
        value = value.data
    for child in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ():
        yield from every(child)


SOURCES = ['return ' + e for e in SAME] + [ours for ours, _ in PROGRAMS]


def test_no_new_node_kinds_and_distinct_identity():
    """검사기·실행기는 새 표기를 모른다. 영수증과 재개는 노드의 정체로 자리를 찾으므로 겹치면 안 된다."""
    known = {'sequence', 'bind', 'return', 'assert', 'if', 'repeat', 'pure_call', 'builtin', 'lambda', 'ref', 'literal',
             'list', 'record', 'field', 'index', 'slice', 'binary', 'unary', 'conditional', 'format', 'parallel'}
    for source in SOURCES:
        nodes = list({id(n): n for n in every(parse(source))}.values())
        assert {n.kind for n in nodes} <= known, source
        ids = [n.id for n in nodes if n.kind in ('bind', 'lambda', 'pure_call', 'repeat', 'if', 'sequence')]
        assert len(ids) == len(set(ids)), (source, sorted(i for i in ids if ids.count(i) > 1))


def test_internal_names_cannot_be_written():
    for name in (n for n in CONTRACTS if n[0] == '.'):
        with pytest.raises(Fault):
            parse(f'return {name}([1], 1)')
    assert 'split' in METHODS and 'format' not in METHODS


def test_work_is_bounded():
    for source in ('return len(range(10**9))', 'return "ab" * 10**9', 'return "a".ljust(10**9)',
                   '$k=1;return f"{$k:>99999999}"', 'while true { $x = 1 }'):
        try:
            assert not run(source)['success']
        except Fault:
            pass


def test_truncated_programs_fail_as_language_faults():
    """쓰다 만 프로그램도 파서의 말로 거절한다(파이썬 예외가 새지 않는다)."""
    for source in sorted(set(SOURCES)):
        for cut in range(len(source)):
            try:
                parse(source[:cut])
            except Fault:
                pass


def test_nested_brackets_stay_linear():
    import time
    started = time.monotonic()
    parse('return ' + '[' * 40 + ']' * 40)
    parse('return ' + '{a:' * 40 + '1' + '}' * 40)
    assert time.monotonic() - started < 2


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


@pytest.mark.parametrize('code,expected', [
    ('[r.x[0:1] for r in $a if r.x != null]', ['a', 'c']),
    ('map(filter($a, ($r)=>$r.x != null), ($r)=>upper($r.x))', ['A', 'C']),
    ('[r.x * 2 for r in $b if r.x != null and r.x > 1]', [4]),
    ('[r.x for r in [r for r in $b if r.x != null] if r.x > 1]', [2]),
    ('[r.x[0:1] for r in $a if r.x == null and r.x != null]', []),       # 있을 수 없는 조건 = 빈 목록
])
def test_a_condition_in_a_comprehension_is_known_in_its_body(code, expected):
    """`[f(x) for x in xs if x != null]` — 파이썬에서 가장 흔한 문장이 검사에서 막히지 않는다."""
    assert run('$a=[{x:"a"},{x:null},{x:"c"}]\n$b=[{x:1},{x:null},{x:2}]\nreturn ' + code)['value'] == expected


def test_a_slice_is_not_the_input_it_was_cut_from():
    source = '[def:해]($날){return number($날[0:4])}\n[def:다음해]($날){return [fn:해]{날:$날} + 1}\nreturn [fn:다음해]{날:"2026-12-01"}'
    assert run(source)['value'] == 2027
