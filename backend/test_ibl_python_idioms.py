"""기본 형마다 흔한 조립 꼴을 진짜 파이썬과 견준다(2026-12-23, 사용자 지시).

파이썬의 늘 보이는 형(str·int·float·bool·list·dict·set·tuple·range …)마다 그 형으로 흔히 짜는 꼴을 모았다.
꼴 하나는 넷 가운데 하나여야 한다:
  같은 값 / 대신 쓸 꼴을 말하는 거절(REFUSED) / 적어 둔 다른 값(DIFFERENT) / 대신할 것이 없는 거절(NO_WAY).
어디에도 들지 않으면 시험이 실패한다 — 말없이 다른 값과 길 없는 거절이 새로 생기지 못하게 한다.
새 꼴은 IDIOMS 에 한 줄 더하면 된다. 정본 설계 = docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md 15절.
"""
import boot_paths  # noqa: F401
import collections
import datetime
import itertools
import math
import re
import statistics
from decimal import Decimal

import pytest

from common.expression_ir import Fault
from test_ibl_python_notation import run

VALUES = {'xs': [3, 1, 2],
 'ys': [2, 5],
 'e': [],
 'z': None,
 'k': 7,
 'n': 1234567.891,
 'neg': -7,
 's': '  Hello, World  ',
 'w': 'hello world',
 't': 'a,b,,c',
 'num': '42',
 'd': {'b': 1, 'a': 2},
 'd2': {'a': 9, 'c': 3},
 'nest': {'a': {'b': 5}},
 'ws': ['b', 'a', 'b', 'c', 'a', 'b'],
 'pairs': [['x', 1], ['y', 2]],
 'rows': [{'name': 'a', 'n': 3, 'ok': True, 'g': 'p'},
          {'name': 'b', 'n': 1, 'ok': False, 'g': 'q'},
          {'name': 'c', 'n': 2, 'ok': True, 'g': 'p'}],
 'grid': [[1, 2, 3], [4, 5, 6]],
 'flags': [True, False, True]}

IDIOMS = r'''
# str
$w[0]
$w[-1]
$w[1:4]
$w[:5]
$w[6:]
$w[::-1]
$w[::2]
len($w)
$w + "!"
$w * 2
$w.upper()
$w.lower()
$w.title()
$w.capitalize()
$w.swapcase()
$s.strip()
$s.lstrip()
$s.rstrip()
$s.strip().lower()
$w.split()
$w.split(" ")
$t.split(",")
$t.split(",", 1)
$w.rsplit(" ", 1)
"a\nb\nc".splitlines()
$w.replace("l", "L")
$w.replace("l", "L", 1)
$w.startswith("he")
$w.endswith("ld")
$w.startswith(("x", "he"))
$w.find("o")
$w.find("zz")
$w.rfind("o")
$w.index("o")
$w.count("l")
$w.partition(" ")
$w.rpartition(" ")
" ".join(["a", "b"])
", ".join(str(x) for x in $xs)
"-".join(reversed($w.split()))
$num.isdigit()
$w.isalpha()
$w.isalnum()
$w.islower()
$w.isupper()
$s.isspace()
$num.zfill(5)
$num.rjust(5, "0")
$num.ljust(5, ".")
$num.center(6, "*")
"{} and {}".format(1, 2)
"{0}-{1}".format("a", "b")
"{name}".format(name="x")
"%d items" % 3
"%s=%s" % ("a", 1)
"%.2f" % 3.14159
str($k) + "개"
"a" < "b"
"abc" < "abd"
"Z" < "a"
sorted($w)
sorted($ws)
min($ws)
max($ws)
ord("a")
chr(97)
$w.encode()
"ab" == "ab"
"ab" != "ba"
$w.casefold()
$w.removeprefix("hello ")
$w.removesuffix(" world")
repr($w)
[c.upper() for c in $w if c != " "]
"".join(sorted($w))
$w.split()[0][0].upper()
len($w.split())
$w[0].upper() + $w[1:]
"ab" in $w
$w.strip("hd")
"a-b_c".replace("-", " ").replace("_", " ").split()
# int·float
7 // 2
-7 // 2
7 % 3
-7 % 3
2 ** 10
2 ** -1
2 ** 0.5
10 / 4
10 / 5
1 / 3
abs(-3)
abs(-2.5)
round(3.14159, 2)
round(2.5)
round(3.5)
round(-2.5)
round(1234.5678, -2)
round(7)
divmod(7, 2)
pow(2, 3)
pow(2, 3, 5)
min(3, 1, 2)
max(3, 1, 2)
min($xs)
max($xs)
sum($xs)
sum($xs) / len($xs)
int("42") + 1
float("3.5") * 2
int(7.9)
int("0042")
float("1e3")
int("ff", 16)
bin(5)
hex(255)
oct(8)
5 & 3
5 | 3
5 ^ 3
1 << 4
16 >> 2
~5
7 == 7.0
0.1 + 0.2 == 0.3
1e3
1_000_000
3.0.is_integer()
(3.5).is_integer()
float("inf") > 1
math.floor(2.7)
math.ceil(2.1)
math.sqrt(16)
math.isclose(0.1 + 0.2, 0.3)
-$k
+$k
$k // 2 * 2 + $k % 2
100 * 3 / 7
round(100 * 3 / 7, 1)
int(round(2.6))
1 if $k % 2 == 0 else 0
$k % 2 == 1
str($k).zfill(3)
len(str($k))
# bool
True and False
True or False
not True
True and 1 < 2
$k > 3 and $k < 10
$k > 3 or $k < 0
bool(1)
bool(0)
bool("")
bool("a")
bool([])
bool([0])
bool(None)
True + 1
True == 1
sum($flags)
sum(x > 1 for x in $xs)
sum(1 for x in $xs if x > 1)
len([x for x in $xs if x > 1])
any($flags)
all($flags)
any(x > 2 for x in $xs)
all(x > 0 for x in $xs)
any([])
all([])
int(True)
str(True)
True if $k else False
not $e
$xs and $xs[0]
$z or "기본"
"yes" if $flags[0] else "no"
$flags.count(True)
[not f for f in $flags]
True is True
$k == 7 and "seven"
($k > 1) & ($k < 9)
# list
$xs[0]
$xs[-1]
$xs[1:]
$xs[:-1]
$xs[::2]
$xs[::-1]
$xs[10:]
$xs[1:2]
len($xs)
$xs + $ys
$xs * 2
3 in $xs
9 not in $xs
$xs.index(1)
$xs.count(3)
sorted($xs)
sorted($xs, reverse=True)
sorted($xs)[:2]
sorted($xs)[-2:]
list(reversed($xs))
$xs == [3, 1, 2]
$xs != $ys
$xs.copy()
list($xs)
[x for x in $xs if x != 1]
[x * x for x in $xs]
[x for x in $xs if x in $ys]
[x for x in $xs if x not in $ys]
[y for row in $grid for y in row]
sum($grid, [])
[sum(row) for row in $grid]
[row[0] for row in $grid]
[list(col) for col in zip(*$grid)]
list(zip($xs, $ys))
list(zip($xs, $xs[1:]))
[b - a for a, b in zip($xs, $xs[1:])]
list(enumerate($xs))
[i for i, x in enumerate($xs) if x > 1]
[[i, x] for i, x in enumerate($xs, 1)]
list(map(str, $xs))
list(map(lambda x: x + 1, $xs))
list(filter(lambda x: x > 1, $xs))
list(filter(None, [0, 1, "", "a"]))
[$xs[i:i+2] for i in range(0, len($xs), 2)]
list(dict.fromkeys($ws))
list(set($ws))
sorted(set($ws))
len(set($ws))
max($xs) - min($xs)
$xs.index(max($xs))
max(range(len($xs)), key=lambda i: $xs[i])
sum($xs) / len($xs) if $xs else 0
$xs[0] if $xs else None
$e[0] if $e else None
len($e) == 0
$xs[5]
max($e)
max($e, default=0)
sorted($rows, key=lambda r: r["n"])[0]["name"]
sorted($rows, key=lambda r: (r["g"], -r["n"]))[0]["name"]
sorted($rows, key=lambda r: [r["g"], -r["n"]])[0]["name"]
[r["name"] for r in $rows if r["ok"]]
[r["name"] for r in sorted($rows, key=lambda r: r["n"], reverse=True)][:2]
sum(r["n"] for r in $rows)
sum(r["n"] for r in $rows if r["g"] == "p")
max($rows, key=lambda r: r["n"])["name"]
[r for r in $rows if r["n"] == max(x["n"] for x in $rows)][0]["name"]
next(r for r in $rows if r["n"] == 1)["name"]
next((r for r in $rows if r["n"] == 9), None)
[*$xs, *$ys]
[x for x in $xs] == $xs
$xs + [4]
[0] + $xs
", ".join(map(str, $xs))
len([r for r in $rows if r["ok"]]) / len($rows)
[[r["name"], r["n"]] for r in $rows]
[x for i, x in enumerate($ws) if x not in $ws[:i]]
[x for x in $ws if $ws.count(x) > 1]
list(range(len($xs)))
[$xs[i] for i in range(len($xs) - 1, -1, -1)]
# dict
$d["a"]
$d.get("a")
$d.get("x")
$d.get("x", 0)
$d["x"]
list($d.keys())
list($d.values())
list($d.items())
len($d)
"a" in $d
"x" not in $d
sorted($d)
sorted($d.items())
sorted($d.items(), key=lambda kv: kv[1])
sorted($d, key=$d.get)
sorted($d, key=lambda k: $d[k], reverse=True)
max($d, key=$d.get)
max($d, key=lambda k: $d[k])
min($d.values())
sum($d.values())
{**$d, **$d2}
$d | $d2
{**$d, "z": 0}
{k: v for k, v in $d.items() if v > 1}
{k: v * 2 for k, v in $d.items()}
{k.upper(): v for k, v in $d.items()}
{v: k for k, v in $d.items()}
{str(v): k for k, v in $d.items()}
dict(zip(["a", "b"], [1, 2]))
dict($pairs)
dict(sorted($d.items()))
dict(a=1, b=2)
dict.fromkeys(["a", "b"], 0)
list($d.items())[0]
[k for k, v in $d.items() if v == max($d.values())]
$nest["a"]["b"]
$nest.get("a", {}).get("b")
$nest.get("x", {}).get("b")
$d == {"a": 2, "b": 1}
[f"{k}={v}" for k, v in sorted($d.items())]
f"{1 + 1}"
{r["name"]: r["n"] for r in $rows}
{r["name"]: r for r in $rows}["b"]["n"]
{g: [r["name"] for r in $rows if r["g"] == g] for g in sorted(set(r["g"] for r in $rows))}
{g: sum(r["n"] for r in $rows if r["g"] == g) for g in ["p", "q"]}
{w: $ws.count(w) for w in $ws}
collections.Counter($ws)
collections.Counter($ws).most_common(1)
collections.Counter($ws).most_common(2)
collections.Counter($ws)["b"]
collections.Counter(r["g"] for r in $rows)
sorted(collections.Counter($ws).items(), key=lambda kv: -kv[1])[0][0]
len($d) == 0
bool($d)
$d.copy()
list($d)[0]
any(v > 1 for v in $d.values())
{k: $d[k] for k in ["a"]}
{k: v for k, v in $d.items() if k != "a"}
[{"k": k, "v": v} for k, v in $d.items()]
# set
set($ws)
{x for x in $ws}
set($xs) & set($ys)
set($xs) | set($ys)
set($xs) - set($ys)
set($xs) ^ set($ys)
sorted(set($xs) & set($ys))
sorted(set($xs) | set($ys))
sorted(set($xs) - set($ys))
set($xs) == set([1, 2, 3])
set($ys) <= set([2, 5, 9])
2 in set($xs)
len(set($ws)) == len($ws)
sorted({r["g"] for r in $rows})
frozenset($xs)
# tuple
(1, 2)
(1,)
(1, 2)[0]
tuple($xs)
len((1, 2, 3))
(1, 2) + (3,)
(1, 2) < (1, 3)
(1, 2) == (1, 2)
[(x, x * 2) for x in $xs]
[a for a, b in [(1, 2), (3, 4)]]
sorted([(2, "b"), (1, "z"), (2, "a")])
max([(1, "a"), (3, "b")])[1]
dict([("a", 1), ("b", 2)])
list(zip(*[(1, "a"), (2, "b")]))
divmod(17, 5)[1]
[x for x, _ in $pairs]
[n for _, n in $pairs]
min((r["n"], r["name"]) for r in $rows)[1]
# range·enumerate·zip·map·filter·reversed·slice
list(range(5))
list(range(2, 8, 2))
list(range(5, 0, -1))
len(range(10))
3 in range(5)
sum(range(1, 11))
range(3)[1]
list(reversed(range(3)))
[i * i for i in range(4)]
list(zip(range(3), "abc"))
list(zip([1, 2, 3], [4, 5]))
list(zip($xs, $ys, $xs))
list(enumerate("ab"))
dict(enumerate("ab"))
list(map(int, ["1", "2"]))
list(map(lambda a, b: a + b, $xs, $ys))
list(map(str.upper, ["a"]))
list(filter(str.isdigit, ["1", "a"]))
sum(map(len, $ws))
list(reversed($ws))[0]
$xs[slice(1, 3)]
list(itertools.chain($xs, $ys))
list(itertools.accumulate($xs))
[list(g) for k, g in itertools.groupby(sorted($ws))]
[[k, len(list(g))] for k, g in itertools.groupby(sorted($ws))]
# None
$z is None
$z is not None
$z == None
$k if $z is None else $z
$z if $z is not None else 0
$z or 0
[x for x in [1, None, 2] if x is not None]
isinstance($d, dict)
isinstance($xs, list)
isinstance($w, str)
isinstance($k, (int, float))
isinstance($n, (int, float))
isinstance($flags[0], bool)
isinstance($w, (list, dict))
isinstance($z, dict)
isinstance($num, (int, float))
[isinstance(x, dict) for x in [$d, $xs, $w, $k, $z]]
[x for x in $pairs[0] if isinstance(x, str)]
isinstance($k, int)
isinstance($n, float)
type($d) == dict
isinstance(True, (int, float))
str(None)
None == 0
len([x for x in [1, None] if x is None])'''

# 거절하되 대신 쓸 꼴을 말한다 — (꼴, 거절문에 있어야 하는 말)
REFUSED = {
    '$w * 2': '"".join([$글] * 3)',
    '$w.startswith(("x", "he"))': '목록 [a, b]',
    '"{} and {}".format(1, 2)': 'f"{$값}"',
    '"{0}-{1}".format("a", "b")': 'f"{$값}"',
    '"{name}".format(name="x")': 'f"{$값}"',
    '"%d items" % 3': 'f"{$값:.2f}"',
    '"%s=%s" % ("a", 1)': '목록 [a, b]',
    '"%.2f" % 3.14159': 'f"{$값:.2f}"',
    'sorted($w)': 'list($글)',
    '$w.encode()': '글자 그대로',
    'repr($w)': 'json($값)',
    '"".join(sorted($w))': 'list($글)',
    'divmod(7, 2)': '[a // b, a % b]',
    'pow(2, 3)': 'math.pow',
    'pow(2, 3, 5)': 'math.pow',
    'bin(5)': 'f"{$수:',
    'hex(255)': 'f"{$수:',
    'oct(8)': 'f"{$수:',
    '3.0.is_integer()': '$수 % 1 == 0',
    '(3.5).is_integer()': '$수 % 1 == 0',
    'math.isclose(0.1 + 0.2, 0.3)': 'abs($a - $b)',
    'bool(1)': 'len($목록) > 0',
    'bool(0)': 'len($목록) > 0',
    'bool("")': 'len($목록) > 0',
    'bool("a")': 'len($목록) > 0',
    'bool([])': 'len($목록) > 0',
    'bool([0])': 'len($목록) > 0',
    'bool(None)': 'len($목록) > 0',
    'True + 1': '1 if 조건 else 0',
    'sum($flags)': '1 if 조건 else 0',
    'sum(x > 1 for x in $xs)': '1 if 조건 else 0',
    'int(True)': '1 if 조건 else 0',
    'True if $k else False': 'len($목록) == 0',
    'not $e': 'len($목록) == 0',
    '$xs and $xs[0]': 'len($목록) == 0',
    '$z or "기본"': 'coalesce($값, 기본값)',
    '$k == 7 and "seven"': 'len($목록) == 0',
    '$xs.copy()': '그대로 쓰면 됩니다',
    'sum($grid, [])': '[y for 행 in $목록 for y in 행]',
    '[list(col) for col in zip(*$grid)]': '[[행[i] for 행 in $행들]',
    'list(filter(None, [0, 1, "", "a"]))': 'x != null',
    'list(dict.fromkeys($ws))': 'unique($목록)',
    'list(set($ws))': 'unique',
    'sorted(set($ws))': 'unique',
    'len(set($ws))': 'unique',
    'sum($xs) / len($xs) if $xs else 0': 'len($목록) == 0',
    '$xs[0] if $xs else None': 'len($목록) == 0',
    '$e[0] if $e else None': 'len($목록) == 0',
    'max($e, default=0)': 'len($목록) == 0 ? 기본값',
    'sorted($rows, key=lambda r: (r["g"], -r["n"]))[0]["name"]': '목록 [a, b]',
    'next(r for r in $rows if r["n"] == 1)["name"]': '[x for x in $목록 if 조건][0]',
    'next((r for r in $rows if r["n"] == 9), None)': '[x for x in $목록 if 조건][0]',
    'sorted($d)': 'list($레코드)',
    'sorted($d, key=$d.get)': 'lambda k: $레코드',
    'sorted($d, key=lambda k: $d[k], reverse=True)': 'list($레코드)',
    'max($d, key=$d.get)': 'lambda k: $레코드',
    'max($d, key=lambda k: $d[k])': 'list($레코드)',
    '$d | $d2': 'union($a, $b)',
    '{v: k for k, v in $d.items()}': 'str($키)',
    'dict(a=1, b=2)': '{a: 1}',
    'dict.fromkeys(["a", "b"], 0)': 'unique($목록)',
    '{g: [r["name"] for r in $rows if r["g"] == g] for g in sorted(set(r["g"] for r in $rows))}': 'unique',
    '{w: $ws.count(w) for w in $ws}': 'collections.Counter($목록)',
    'bool($d)': 'len($목록) > 0',
    '$d.copy()': '그대로 쓰면 됩니다',
    'set($ws)': 'unique',
    '{x for x in $ws}': 'unique',
    'set($xs) & set($ys)': 'unique',
    'set($xs) | set($ys)': 'union($a, $b)',
    'set($xs) - set($ys)': 'unique',
    'set($xs) ^ set($ys)': 'union($a, $b)',
    'sorted(set($xs) & set($ys))': 'unique',
    'sorted(set($xs) | set($ys))': 'union($a, $b)',
    'sorted(set($xs) - set($ys))': 'unique',
    'set($xs) == set([1, 2, 3])': 'unique',
    'set($ys) <= set([2, 5, 9])': 'unique',
    '2 in set($xs)': 'unique',
    'len(set($ws)) == len($ws)': 'unique',
    'sorted({r["g"] for r in $rows})': 'unique',
    'frozenset($xs)': 'unique',
    '(1, 2)': '목록 [a, b]',
    '(1,)': '목록 [a, b]',
    '(1, 2)[0]': '목록 [a, b]',
    'tuple($xs)': '목록 [a, b]',
    'len((1, 2, 3))': '목록 [a, b]',
    '(1, 2) + (3,)': '목록 [a, b]',
    '(1, 2) < (1, 3)': '목록 [a, b]',
    '(1, 2) == (1, 2)': '목록 [a, b]',
    '[(x, x * 2) for x in $xs]': '목록 [a, b]',
    '[a for a, b in [(1, 2), (3, 4)]]': '목록 [a, b]',
    'sorted([(2, "b"), (1, "z"), (2, "a")])': '목록 [a, b]',
    'max([(1, "a"), (3, "b")])[1]': '목록 [a, b]',
    'dict([("a", 1), ("b", 2)])': '목록 [a, b]',
    'list(zip(*[(1, "a"), (2, "b")]))': '[[행[i] for 행 in $행들]',
    'divmod(17, 5)[1]': '[a // b, a % b]',
    'min((r["n"], r["name"]) for r in $rows)[1]': '목록 [a, b]',
    'list(zip(range(3), "abc"))': 'list($글)',
    'list(enumerate("ab"))': 'list($글)',
    'dict(enumerate("ab"))': 'list($글)',
    'list(map(lambda a, b: a + b, $xs, $ys))': 'zip($xs, $ys)',
    'list(map(str.upper, ["a"]))': 'lambda x: x.upper()',
    'list(filter(str.isdigit, ["1", "a"]))': 'lambda x: x.upper()',
    '$xs[slice(1, 3)]': '$목록[1:3]',
    '$z or 0': 'coalesce($값, 기본값)',
    'isinstance($k, int)': 'isinstance($값, (int, float))',
    'isinstance($n, float)': 'isinstance($값, (int, float))',
    'type($d) == dict': 'isinstance($값, dict)',
    '($k > 1) & ($k < 9)': '둘 다 참인지는 and',
}

# 거절문이 댄 꼴을 실제 식으로 옮긴 것 — 돌려서 파이썬의 값과 견준다(2026-12-23).
# 거절문의 "대신 쓸 꼴"이 실제로 서고 같은 값을 내는지는 여기서만 잰다. REFUSED 의 꼴마다 한 줄이 있어야 한다.
# (꼴: 대신 쓸 식) 또는 (꼴: [대신 쓸 식, 견줄 파이썬 식]) — 뒤의 것은 대신 쓸 꼴의 값이 원래 꼴과 모양이 다를 때다
# (repr 의 작은따옴표, 수가 키인 dict, bytes).
WAYS = {
    '$w * 2': '"".join([$w] * 2)',
    '$w.startswith(("x", "he"))': '$w.startswith(["x", "he"])',
    '"{} and {}".format(1, 2)': 'f"${1} and ${2}"',
    '"{0}-{1}".format("a", "b")': '''f"${'a'}-${'b'}"''',
    '"{name}".format(name="x")': '''f"${'x'}"''',
    '"%d items" % 3': 'f"${3} items"',
    '"%s=%s" % ("a", 1)': '''f"${'a'}=${1}"''',
    '"%.2f" % 3.14159': 'f"${3.14159:.2f}"',
    'sorted($w)': 'sorted(list($w))',
    '$w.encode()': ['$w', '$w'],
    'repr($w)': ['json($w)', '\'"\' + $w + \'"\''],
    '"".join(sorted($w))': '"".join(sorted(list($w)))',
    'divmod(7, 2)': '[7 // 2, 7 % 2]',
    'pow(2, 3)': 'math.pow(2, 3)',
    'pow(2, 3, 5)': 'math.pow(2, 3) % 5',
    'bin(5)': '"0b" + f"${5:b}"',
    'hex(255)': '"0x" + f"${255:x}"',
    'oct(8)': '"0o" + f"${8:o}"',
    '3.0.is_integer()': '3.0 % 1 == 0',
    '(3.5).is_integer()': '3.5 % 1 == 0',
    'math.isclose(0.1 + 0.2, 0.3)': 'abs((0.1 + 0.2) - 0.3) < 0.000000001',
    'bool(1)': '1 != 0',
    'bool(0)': '0 != 0',
    'bool("")': 'len("") > 0',
    'bool("a")': 'len("a") > 0',
    'bool([])': 'len([]) > 0',
    'bool([0])': 'len([0]) > 0',
    'bool(None)': 'null != null',
    'True + 1': '(1 if true else 0) + 1',
    'sum($flags)': 'sum([1 if x else 0 for x in $flags])',
    'sum(x > 1 for x in $xs)': 'len([x for x in $xs if x > 1])',
    'int(True)': '1 if true else 0',
    'True if $k else False': '$k != 0',
    'not $e': 'len($e) == 0',
    '$xs and $xs[0]': '$xs if len($xs) == 0 else $xs[0]',
    '$z or "기본"': 'coalesce($z, "기본")',
    '$k == 7 and "seven"': '"seven" if $k == 7 else false',
    '$xs.copy()': '$xs',
    'sum($grid, [])': '[y for 행 in $grid for y in 행]',
    '[list(col) for col in zip(*$grid)]': '[[행[i] for 행 in $grid] for i in range(len($grid[0]))]',
    'list(filter(None, [0, 1, "", "a"]))': '[x for x in [0, 1, "", "a"] if x != null and x != 0 and x != ""]',
    'list(dict.fromkeys($ws))': 'unique($ws)',
    'list(set($ws))': 'unique($ws)',
    'sorted(set($ws))': 'sorted(unique($ws))',
    'len(set($ws))': 'len(unique($ws))',
    'sum($xs) / len($xs) if $xs else 0': 'sum($xs) / len($xs) if len($xs) > 0 else 0',
    '$xs[0] if $xs else None': '$xs[0] if len($xs) > 0 else null',
    '$e[0] if $e else None': '$e[0] if len($e) > 0 else null',
    'max($e, default=0)': 'len($e) == 0 ? 0 : max($e)',
    'sorted($rows, key=lambda r: (r["g"], -r["n"]))[0]["name"]': 'sorted($rows, key=lambda r: [r["g"], -r["n"]])[0]["name"]',
    'next(r for r in $rows if r["n"] == 1)["name"]': '[r for r in $rows if r["n"] == 1][0]["name"]',
    'next((r for r in $rows if r["n"] == 9), None)': '(lambda m: m[0] if len(m) > 0 else null)([r for r in $rows if r["n"] == 9])',
    'sorted($d)': 'sorted(list($d))',
    'sorted($d, key=$d.get)': 'sorted(list($d), key=lambda k: $d[k])',
    'sorted($d, key=lambda k: $d[k], reverse=True)': 'sorted(list($d), key=lambda k: $d[k], reverse=true)',
    'max($d, key=$d.get)': 'max(list($d), key=lambda k: $d[k])',
    'max($d, key=lambda k: $d[k])': 'max(list($d), key=lambda k: $d[k])',
    '$d | $d2': '{**$d, **$d2}',
    '{v: k for k, v in $d.items()}': ['{str(v): k for k, v in $d.items()}', '{str(v): k for k, v in $d.items()}'],
    'dict(a=1, b=2)': '{a: 1, b: 2}',
    'dict.fromkeys(["a", "b"], 0)': '{k: 0 for k in unique(["a", "b"])}',
    '{g: [r["name"] for r in $rows if r["g"] == g] for g in sorted(set(r["g"] for r in $rows))}':
        '{g: [r["name"] for r in $rows if r["g"] == g] for g in sorted(unique([r["g"] for r in $rows]))}',
    '{w: $ws.count(w) for w in $ws}': 'collections.Counter($ws)',
    'bool($d)': 'len($d) > 0',
    '$d.copy()': '$d',
    'set($ws)': 'unique($ws)',
    '{x for x in $ws}': 'unique($ws)',
    'set($xs) & set($ys)': 'intersection($xs, $ys)',
    'set($xs) | set($ys)': 'union($xs, $ys)',
    'set($xs) - set($ys)': 'difference($xs, $ys)',
    'set($xs) ^ set($ys)': 'union(difference($xs, $ys), difference($ys, $xs))',
    'sorted(set($xs) & set($ys))': 'sorted(intersection($xs, $ys))',
    'sorted(set($xs) | set($ys))': 'sorted(union($xs, $ys))',
    'sorted(set($xs) - set($ys))': 'sorted(difference($xs, $ys))',
    'set($xs) == set([1, 2, 3])': 'sorted(unique($xs)) == sorted(unique([1, 2, 3]))',
    'set($ys) <= set([2, 5, 9])': 'all([y in [2, 5, 9] for y in $ys])',
    '2 in set($xs)': '2 in $xs',
    'len(set($ws)) == len($ws)': 'len(unique($ws)) == len($ws)',
    'sorted({r["g"] for r in $rows})': 'sorted(unique([r["g"] for r in $rows]))',
    'frozenset($xs)': 'unique($xs)',
    '(1, 2)': '[1, 2]',
    '(1,)': '[1]',
    '(1, 2)[0]': '[1, 2][0]',
    'tuple($xs)': '$xs',
    'len((1, 2, 3))': 'len([1, 2, 3])',
    '(1, 2) + (3,)': '[1, 2] + [3]',
    '(1, 2) < (1, 3)': '[1, 2] < [1, 3]',
    '(1, 2) == (1, 2)': '[1, 2] == [1, 2]',
    '[(x, x * 2) for x in $xs]': '[[x, x * 2] for x in $xs]',
    '[a for a, b in [(1, 2), (3, 4)]]': '[a for a, b in [[1, 2], [3, 4]]]',
    'sorted([(2, "b"), (1, "z"), (2, "a")])': 'sorted([[2, "b"], [1, "z"], [2, "a"]])',
    'max([(1, "a"), (3, "b")])[1]': 'max([[1, "a"], [3, "b"]])[1]',
    'dict([("a", 1), ("b", 2)])': 'dict([["a", 1], ["b", 2]])',
    'list(zip(*[(1, "a"), (2, "b")]))': '[[행[i] for 행 in [[1, "a"], [2, "b"]]] for i in range(2)]',
    'divmod(17, 5)[1]': '[17 // 5, 17 % 5][1]',
    'min((r["n"], r["name"]) for r in $rows)[1]': 'min([[r["n"], r["name"]] for r in $rows])[1]',
    'list(zip(range(3), "abc"))': 'list(zip(range(3), list("abc")))',
    'list(enumerate("ab"))': 'list(enumerate(list("ab")))',
    'dict(enumerate("ab"))': ['{str(i): c for i, c in enumerate(list("ab"))}', '{str(i): c for i, c in enumerate("ab")}'],
    'list(map(lambda a, b: a + b, $xs, $ys))': '[a + b for a, b in zip($xs, $ys)]',
    'list(map(str.upper, ["a"]))': 'list(map(lambda x: x.upper(), ["a"]))',
    'list(filter(str.isdigit, ["1", "a"]))': 'list(filter(lambda x: x.isdigit(), ["1", "a"]))',
    '$xs[slice(1, 3)]': '$xs[1:3]',
    '$z or 0': 'coalesce($z, 0)',
    'isinstance($k, int)': 'isinstance($k, (int, float))',
    'isinstance($n, float)': 'isinstance($n, (int, float))',
    'type($d) == dict': 'isinstance($d, dict)',
    '($k > 1) & ($k < 9)': '($k > 1) and ($k < 9)',
}

# 파이썬과 다른 값 — 명세의 예외 표에 적힌 것만. (꼴: [여기서의 값, 까닭])
DIFFERENT = {
    '"Z" < "a"': [False, '글자의 순서는 대소문자를 가리지 않는다'],
    '0.1 + 0.2 == 0.3': [True, '십진수로 계산한다'],
    'True == 1': [False, '참거짓은 수가 아니다'],
    'isinstance(True, (int, float))': [False, '참거짓은 수가 아니다'],
    'str(True)': ["true", '글자로 바꾼 참거짓은 소문자다'],
    'f"{1 + 1}"': ["{1 + 1}", '`$` 없는 중괄호는 글자다. 값은 f"${1 + 1}"'],
}

# 대신할 것이 없는 거절 — 이 언어가 하지 않는 일. (꼴: 까닭)
NO_WAY = {
    'ord("a")': '글자의 번호는 다루지 않는다',
    'chr(97)': '글자의 번호는 다루지 않는다',
    'int("ff", 16)': '진법을 바꿔 읽지 않는다',
    '16 >> 2': '`>>`는 파이프다',
    'float("inf") > 1': '끝없는 수는 값이 아니다',
    'str(None)': 'null 을 글자로 바꾸지 않는다',
    '5 | 3': '비트 연산은 없다',
    '5 ^ 3': '비트 연산은 없다',
    '5 & 3': '비트 연산은 없다',
    '1 << 4': '비트 연산은 없다',
    '~5': '비트 연산은 없다',
}

# 실제 턴에서 거절되던 꼴(2026-11-23~12-23 실행 기록의 식 거절) — 파이썬이 아니라 다른 언어나 옛 버릇에서 온 꼴이라
# 견줄 파이썬 값이 없다. (꼴, 거절문에 있어야 하는 말 — None 이면 이제 값을 낸다, 대신 쓸 식, 그 값)
# 여기 없는 것: `A >> B & C >> D`(어휘 호출이 있어야 선다 — 거절문은 PIPE_TARGET 이 괄호를 말한다).
FROM_TURNS = [
    ('contains($ws, "c")', None, '"c" in $ws', True),
    ('[...$xs, 4]', '[*$a, 값]', '[*$xs, 4]', [3, 1, 2, 4]),
    ('{...$d, c: 3}', '{**$r, 키:값}', '{**$d, c: 3}', {'b': 1, 'a': 2, 'c': 3}),
    ('startswith($w, "he")', '$값.startswith(…)', '$w.startswith("he")', True),
    ('matches($w, "^h")', 're.search(패턴, $글) != null', 're.search("^h", $w) != null', True),
    ('$t[find($t, ",") + 1:]', '$글.find(찾을것)', '$t[$t.find(",") + 1:]', 'b,,c'),
    ('f"{$z}원"', "{coalesce($값, ", """f"{coalesce($z, '-')}원\"""", '-원'),
    ('str($d)', 'json($값)', 'json($d)', '{"b": 1, "a": 2}'),
    ('text($xs)', 'json($값)', 'json($xs)', '[3, 1, 2]'),
    ('str($z)', "str(coalesce($값, '-'))", "str(coalesce($z, '-'))", '-'),
    ('json_parse("[1]")', 'from_json', 'from_json("[1]")', [1]),
    ('$xs.items', '.items/.value를 붙이지 말고', '$xs', [3, 1, 2]),
]

# 파이썬도 오류인 꼴
BOTH_FAIL = {'$d["x"]', 'max($e)', '$xs[5]'}


def _groups():
    out, name = [], None
    for line in IDIOMS.strip().splitlines():
        if line.startswith('# '):
            name = line[2:]
        elif line.strip():
            out.append((name, line))
    return out


def plain(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {k if isinstance(k, str) else '키!' + repr(k): plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return ['집합', sorted(map(repr, value))]
    if isinstance(value, bytes):
        return ['바이트', value.decode()]
    if (isinstance(value, (list, tuple, range)) or hasattr(value, '__next__')
            or type(value).__name__ in ('dict_keys', 'dict_values', 'dict_items')):
        return [plain(v) for v in value]
    return round(float(value), 9) if isinstance(value, (int, float, Decimal)) else repr(value)


def python_raw(expression):
    names = dict(VALUES, collections=collections, itertools=itertools, math=math, statistics=statistics, datetime=datetime)
    return eval(re.sub(r'\$(?=[a-z])', '', expression), names)


def python_value(expression):
    try:
        return True, plain(python_raw(expression))
    except Exception as exc:       # noqa: BLE001 — 파이썬이 무엇으로 거절하든 "값 없음"이다
        return False, type(exc).__name__


def ibl_value(expression):
    try:
        result = run(f'return {expression}', VALUES)
    except Fault as fault:
        return False, str(fault)
    if result.get('success'):
        return True, plain(result['value'])
    return False, str(result.get('error') or '') + str(result.get('diagnostic') or '')


@pytest.mark.parametrize('group, expression', _groups())
def test_every_idiom_is_same_or_refused_with_a_way_or_written_down(group, expression):
    python_ok, expected = python_value(expression)
    ok, got = ibl_value(expression)
    if expression in REFUSED:
        assert not ok, f'이제 값을 낸다: {got!r} — REFUSED 에서 빼고 파이썬과 같은지 보라'
        assert REFUSED[expression] in got, got
    elif expression in NO_WAY:
        assert not ok, f'이제 값을 낸다: {got!r}'
    elif expression in DIFFERENT:
        assert ok and got == plain(DIFFERENT[expression][0]) and got != expected, got
    elif expression in BOTH_FAIL:
        assert not python_ok and not ok
    else:
        assert python_ok, f'파이썬이 거절한다({expected}) — BOTH_FAIL 에 적으라'
        assert ok, f'거절: {got}'
        assert got == expected


@pytest.mark.parametrize('expression', sorted(REFUSED))
def test_the_way_a_refusal_names_runs_and_gives_pythons_value(expression):
    """거절문이 "이렇게 쓰라"고 한 꼴이 실제로 서고, 파이썬이 원래 꼴에 주는 값을 낸다."""
    way = WAYS[expression]
    way, python = way if isinstance(way, list) else (way, expression)
    expected = python_raw(python)
    ok, got = ibl_value(way)
    assert ok, f'대신 쓸 꼴이 거절된다: {way} — {got}'
    if isinstance(expected, (set, frozenset)) or python.startswith('list(set('):
        # 집합에는 차례가 없다 — 같은 원소가 한 번씩 있는지만 견준다
        assert sorted(map(repr, got)) == sorted(repr(plain(item)) for item in expected), (way, got)
    else:
        assert got == plain(expected.decode() if isinstance(expected, bytes) else expected), (way, got)


@pytest.mark.parametrize('expression, hint, way, value', FROM_TURNS)
def test_forms_refused_in_real_turns_say_a_way_that_runs(expression, hint, way, value):
    ok, got = ibl_value(expression)
    if hint is None:
        assert ok and got == plain(value), got
    else:
        assert not ok and hint in got, got
    ok, got = ibl_value(way)
    assert ok and got == plain(value), (way, got)


def test_the_tables_only_name_idioms_that_are_measured():
    listed = {expression for _, expression in _groups()}
    for table in (REFUSED, DIFFERENT, NO_WAY, BOTH_FAIL):
        assert set(table) <= listed
    assert len(listed) == len(_groups())      # 같은 꼴을 두 번 적지 않는다
    assert set(WAYS) == set(REFUSED)          # 거절에는 빠짐없이 돌려 본 길이 있다


def test_the_measure():
    """남은 빈자리의 크기 — 표를 고치면 이 수도 같이 고친다(줄어드는 쪽이 낫다)."""
    count = collections.Counter(
        'refused' if e in REFUSED else 'no_way' if e in NO_WAY else 'different' if e in DIFFERENT
        else 'both_fail' if e in BOTH_FAIL else 'same' for _, e in _groups())
    assert dict(count) == {'same': 276, 'refused': 108, 'no_way': 11, 'different': 6, 'both_fail': 3}
