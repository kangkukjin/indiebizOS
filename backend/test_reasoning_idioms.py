"""Fresh catalog exposure and composition of table operations."""
import json
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

import ibl_access
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime
from ibl_v2_store import definitions

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'data/idioms'


@pytest.fixture
def run(installed_functions):
    library = definitions()
    registry = load_registry()

    def execute(code, *, failure=None, **inputs):
        plan = compile_program(code, registry, inputs, definitions=library)
        assert not plan.issues, plan.issues
        out = Runtime(plan, inputs).run()
        if failure:
            assert not out['success'] and out['diagnostic']['code'] == failure, out
            return
        assert out['success'], out.get('diagnostic')
        return out['value']

    return execute


def test_default_exposure_and_examples(installed_functions, monkeypatch):
    import runtime_utils
    monkeypatch.setattr(runtime_utils, 'get_base_path', lambda: ROOT)
    monkeypatch.setattr(ibl_access, '_idioms_cache', {'text': None, 't': 0, 'key': None})
    expected = set(json.loads((FOLDER / 'introduced.json').read_text())['names'])
    # Only shipped definitions are installed in this fresh catalog.
    expected &= set(json.loads((FOLDER / 'installed.json').read_text()))
    nodes = set('sense self limbs others engines table'.split())
    block = ibl_access.idioms_map(nodes)
    assert expected == ibl_access.exposed_idiom_names(nodes), block
    lessons = json.loads((FOLDER / 'current_call_lessons.json').read_text())['idioms']
    by_name = {r['name']: r for r in lessons}
    for name in expected:
        assert by_name[name]['inputs'] in block
        plan = compile_program(by_name[name]['example'], load_registry(), definitions=definitions())
        assert not plan.issues, plan.issues


def test_trace_and_filter(run):
    result = run("""
    $paths=[table:trace]{start:"a",next:($x)=>get($g,$x,[])}
    return $paths.items >> [table:filter]{where:($r)=>$r.count>1}
    """, g={'a': ['b', 'c', 'b'], 'b': ['a', 'd'], 'c': ['d']})
    assert [r['node'] for r in result] == ['d']
    assert result[0]['paths'] == [['a', 'b', 'd']]
    assert run('[table:trace]{start:0,next:($x)=>[$x+1],depth:2}')['unexpanded'] == [2]
    run('[table:trace]{start:0,next:($x)=>[$x+1],limit:1}', failure='ARGUMENT_CONTRACT')


def test_solve_and_pareto_ties(run):
    result = run("""
    $pairs=[table:solve]{domains:[2,3,4,5],choose:2,where:($r)=>sum($r.selection)>=7}
    $pairs.items >> [table:pareto]{score:($r)=>[-sum($r.selection),len($r.selection)]}
    """)
    assert [r['candidate']['selection'] for r in result] == [[2, 5], [3, 4]]
    run('[table:pareto]{items:$p,score:($r)=>$r}', p=[[1, 2], [1]], failure='ARGUMENT_CONTRACT')
