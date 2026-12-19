"""Public finite-search contract, including composition and proof boundaries."""
from itertools import combinations, product
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


@pytest.fixture(scope="module")
def registry():
    return load_registry()


def run(registry, code, **inputs):
    plan = compile_program(code, registry, inputs)
    assert not plan.issues, [(i['code'], i['message']) for i in plan.issues]
    out = Runtime(plan, inputs).run()
    assert out['success'], out.get('diagnostic')
    return out['value']


def idiom(name):
    path = Path(__file__).resolve().parents[1] / "data/idioms" / (name + ".ibl")
    return path.read_text().split("\n", 1)[1]


@pytest.mark.parametrize("order", ["xyz", "zyx", "yzx"])
def test_prefix_and_limit(registry, order):
    domains = {k: list(range(10)) for k in order}
    expected = {(x, y, z) for x, y, z in product(range(10), repeat=3)
                if x + y == 2 and y + z == 3}
    expr = '''$d >> [table:solve]{
      partial:($r)=>(not has($r,"x") or not has($r,"y") or $r.x+$r.y==2) and
                (not has($r,"z") or not has($r,"y") or $r.y+$r.z==3),
      limit:$n}'''
    out = run(registry, expr, d=domains, n=10000)
    assert {(r['x'], r['y'], r['z']) for r in out['items']} == expected
    assert out['complete'] and out['total'] == 1000 and out['checked'] == 3
    assert out['visited'] < 1000 and out['pruned'] > 0
    optimum = expr.replace('limit:$n', 'mode:"max",objective:($r)=>$r.x,limit:$n')
    for n in (0, out['visited'] - 1, out['visited']):
        r = run(registry, optimum, d=domains, n=n)
        assert r['optimal'] == r['complete'] == (n == out['visited'])
        assert r['visited'] == n
        if r['optimal']:
            assert r['best'] == max(t[0] for t in expected)
        else:
            assert r['stop'] == 'limit' and r['status'] in ('sat', 'unknown')


@pytest.mark.parametrize('params,status,complete,stop', [
    ('domains:{x:[]},limit:0', 'unsat', True, 'exhausted'),
    ('domains:{},limit:0', 'unknown', False, 'limit'),
    ('domains:{},limit:1', 'sat', True, 'exhausted'),
    ('domains:[1,1],choose:2', 'unsat', True, 'exhausted'),
    ('domains:[],choose:0,mode:"min",cost:($v)=>$v', 'sat', True, 'exhausted'),
    ('domains:{x:[1,2]},where:($r)=>false', 'unsat', True, 'exhausted'),
    ('domains:{x:[1,2]},mode:"first"', 'sat', False, 'first'),
    ('domains:{x:[1,2]},limit:1,where:($r)=>$r.x==2', 'unknown', False, 'limit'),
    ('domains:{x:[2,1]},limit:1,mode:"min",cost:($v)=>$v', 'sat', False, 'limit'),
])
def test_status(registry, params, status, complete, stop):
    r = run(registry, '[table:solve]{' + params + '}')
    assert (r['status'], r['complete'], r['stop']) == (status, complete, stop)
    if not complete:
        assert not r['optimal']


@pytest.mark.parametrize('params', [
    'domains:{x:1}', 'domains:{x:[1]},choose:1', 'domains:[1]',
    'domains:[1],choose:-1', 'domains:{},limit:1.5', 'domains:{},mode:"min"',
    'domains:{},mode:"wrong"', 'domains:{},where:($r)=>1',
    'domains:{},partial:($r)=>$r.missing', 'domains:{},objective:($r)=>0',
    'domains:{},mode:"max",objective:($r)=>false',
    'domains:{x:[1]},mode:"min",cost:($v)=>0.5',
    'domains:{},mode:"min",cost:($v)=>0,objective:($r)=>0',
    'domains:{},where:($r)=>[self:time]{}==null',
])
def test_errors_are_not_unsat(registry, params):
    plan = compile_program('[table:solve]{' + params + '}', registry)
    if not plan.issues:
        result = Runtime(plan).run()
        assert not result['success']
        assert result['diagnostic']['code'] in {
            'ARGUMENT_CONTRACT', 'TYPE_CONTRACT', 'MISSING_FIELD', 'PURE_EXPRESSION'}


def test_combination_bounds_keep_all_ties(registry):
    pool = [-3, 0, 1, 2, -1, 3]
    for mode, extreme in [('min', min), ('max', max)]:
        rows = [p for p in combinations(pool, 3) if sum(p) % 2 == 0]
        best = extreme(map(sum, rows))
        r = run(registry, '''$pool >> [table:solve]{choose:3,mode:$mode,
            cost:($v)=>$v,where:($r)=>sum($r.selection)%2==0}''', pool=pool, mode=mode)
        assert r['optimal'] and r['best'] == best
        assert r['items'] == [{'selection': list(p)} for p in rows if sum(p) == best]


def test_large_binary_choice(registry):
    d = {f'x{i}': [0, 1] for i in range(40)}
    r = run(registry, '$d >> [table:solve]{mode:"min",cost:($v)=>$v}', d=d)
    assert r['total'] == 2**40 and r['visited'] == 80 and r['checked'] == 1
    assert r['optimal'] and r['best'] == 0 and r['items'] == [dict.fromkeys(d, 0)]
    r = run(registry, '$d >> [table:solve]{mode:"min",objective:($r)=>sum(values($r)),limit:80}', d=d)
    assert r['status'] == 'sat' and r['best'] == 0 and not r['optimal']


def test_legacy_order_and_table_pipeline(registry):
    r = run(registry, idiom("solve") + '''
    $d={x:[1,1,2],y:[3,4]}
    $legacy=[fn:풀기]{변수:$d,제약:($r)=>true,한도:2}
    $f=&[table:solve]
    $new=$d >> [table:solve]{where:($r)=>$r.x==2}
    $same=$f{domains:$d,where:($r)=>$r.x==2}
    return {legacy:$legacy,equal:$new==$same,rows:$new >> [table:take]{n:1}}''')
    assert r['legacy']['items'] == [{'x': 1, 'y': 3}, {'x': 2, 'y': 3}]
    assert not r['legacy']['complete'] and r['equal'] and r['rows'] == [{'x': 2, 'y': 3}]


def test_experiment_design(registry):
    # Independent oracle uses all unordered pairs, including uninformative cases.
    cases = [(s, p, c) for s, p, c in product([2, 4, 6, 8], range(1, 5), [1, 2, 4]) if c <= s]

    def predictions(s, p, c):
        return s >= 6, s*p > 12, c == 4 and p >= 2

    def cost(s, p, c):
        return s*p + 2*c

    plans = {(a, b): cost(*a) + cost(*b) for a, b in combinations(cases, 2)
             if sum(x != y for x, y in zip(a, b)) == 1 and cost(*a) + cost(*b) <= 36
             and len(set(zip(predictions(*a), predictions(*b)))) == 3}
    code = idiom("vary") + idiom("distinguish") + '''
    $cases=[fn:바꿔보기]{기준:{},변수:{s:[2,4,6,8],p:[1,2,3,4],c:[1,2,4]}}
      >> [table:filter]{where:($r)=>$r.c<=$r.s}
    $diff=$cases >> [fn:가르기]{예측:($r)=>{A:$r.s>=6,B:$r.s*$r.p>12,C:$r.c==4 and $r.p>=2}}
    $cost=($v)=>$v.사례.s*$v.사례.p+2*$v.사례.c
    $ok=($a,$b)=>len(filter(["s","p","c"],($k)=>$a.사례[$k]!=$b.사례[$k]))==1 and
      $cost($a)+$cost($b)<=36 and len(unique(zip(values($a.예측),values($b.예측))))==3
    $test=($r)=>$ok($r.selection[0],$r.selection[1])
    $all=$diff >> [table:solve]{choose:2,where:$test}
    $best=$diff >> [table:solve]{choose:2,where:$test,mode:"min",cost:$cost}
    return {n:len($cases),split:len($diff),plans:$all,opt:$best}'''
    r = run(registry, code)

    def pairs(result):
        return {tuple(tuple(v['사례'][k] for k in 'spc') for v in row['selection'])
                for row in result['items']}

    assert (r['n'], r['split'], r['plans']['total']) == (44, 24, 276)
    assert r['plans']['complete'] and len(plans) == 13 and pairs(r['plans']) == set(plans)
    assert r['opt']['optimal'] and r['opt']['best'] == min(plans.values()) == 28
    assert pairs(r['opt']) == {p for p, c in plans.items() if c == 28}
    assert len(r['opt']['items']) == 2


def test_rotation_schedule(registry):
    # Twelve shifts, ten teams. Each next team must follow its predecessor cyclically.
    d = {f'shift{i}': list(range(10)) for i in range(12)}
    code = '''$d >> [table:solve]{partial:($r)=>len(keys($r))<2 or
        values($r)[-1]==(values($r)[-2]+1)%10,mode:"min",objective:($r)=>sum(values($r))}'''
    r = run(registry, code, d=d)
    rotations = [[(start + i) % 10 for i in range(12)] for start in range(10)]
    assert r['total'] == 10**12 and r['visited'] == 1110 and r['checked'] == 10
    assert r['optimal'] and r['best'] == min(map(sum, rotations))
    assert [list(row.values()) for row in r['items']] == [min(rotations, key=sum)]


def test_budget_and_cancel_are_not_partial_success(registry):
    from ibl_v2_runtime import Budget
    plan = compile_program('[table:solve]{domains:{x:[1,2,3]}}', registry)
    assert not plan.issues
    for kwargs, code in [({'budget': Budget(rows=1)}, 'BUDGET'),
                         ({'cancel_check': lambda: True}, 'CANCELLED')]:
        out = Runtime(plan, **kwargs).run()
        assert not out['success'] and out['diagnostic']['code'] == code
