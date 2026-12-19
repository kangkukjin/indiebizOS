"""Unweighted shortest paths and the bounds on their representation."""
import random
from collections import defaultdict

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


@pytest.fixture(scope="module")
def run():
    registry = load_registry()

    def execute(code, failure=None, **inputs):
        plan = compile_program(code, registry, inputs)
        assert not plan.issues, plan.issues
        out = Runtime(plan, inputs).run()
        if failure:
            assert not out['success'] and out['diagnostic']['code'] == failure, out
            return
        assert out['success'], out.get('diagnostic')
        return out['value']
    return execute


def test_graph_and_paths(run):
    g = {k: list(v) for k, v in zip('ABCDEFGHJ', ['BBC', 'DE', 'EF', 'G', 'GH', 'H', 'I', 'IJ', 'C'])}
    expr = '[table:trace]{start:"A",next:($x)=>get($g,$x,[]),mode:$m}'
    full = run(expr, g=g, m='all')
    first = run(expr, g=g, m='first')
    assert full['complete'] and not full['unexpanded']
    assert len(full['items']) == 10
    assert sum(r['count'] for r in full['items'][1:]) == 21
    for a, b in zip(full['items'], first['items'], strict=True):
        assert len(a['paths']) == a['count']
        assert {**a, 'paths': a['paths'][:1]} == b
    assert run('"A" >> [table:trace]{next:($x)=>get($g,$x,[])}', g=g) == first


def test_against_simple_paths(run):
    rng = random.Random(127)
    for _ in range(25):
        g = {i: [j for j in 'ABCDE' if rng.random() < .45] for i in 'ABCDE'}
        found = defaultdict(list)
        pending = ['A']
        while pending:
            path = pending.pop()
            found[path[-1]].append(path)
            pending.extend(path + v for v in g[path[-1]] if v not in path)
        expected = {v: sorted(p for p in ps if len(p) == min(map(len, ps))) for v, ps in found.items()}
        out = run('"A" >> [table:trace]{next:($x)=>get($g,$x),mode:"all"}', g=g)
        assert {r['node']: sorted(''.join(p) for p in r['paths']) for r in out['items']} == expected


def test_limits_and_invalid(run):
    expr = '0 >> [table:trace]{next:($x)=>[$x+1],depth:2,mode:"all",path_limit:3}'
    out = run(expr)
    assert out['unexpanded'] == [2] and not out['complete']
    assert run(expr.replace('depth:2', 'depth:0'))['unexpanded'] == [0]
    for opts in ['limit:2', 'mode:"all",path_limit:2', 'path_limit:2']:
        run('0 >> [table:trace]{next:($x)=>[$x+1],' + opts + '}', failure='ARGUMENT_CONTRACT')
    run('0 >> [table:trace]{next:($x)=>[null]}', failure='ARGUMENT_CONTRACT')
    out = run('[table:trace]{start:{k:1},next:($x)=>[{k:1},{k:2},{k:2}]}')
    assert [r['count'] for r in out['items']] == [1, 1]
