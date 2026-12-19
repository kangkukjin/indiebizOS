"""Installed reasoning idioms, composition and boundaries of the conclusions."""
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
SEEDS = json.loads((FOLDER / 'reasoning_seeds.json').read_text())
NAMES = {s['alias'] for s in SEEDS}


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


def test_default_exposure_and_examples(run, monkeypatch):
    import runtime_utils
    monkeypatch.setattr(runtime_utils, 'get_base_path', lambda: ROOT)
    monkeypatch.setattr(ibl_access, '_idioms_cache', {'text': None, 't': 0, 'key': None})
    expected = set(json.loads((FOLDER / 'introduced.json').read_text())['names'])
    # Only shipped definitions are installed in this fresh catalog.
    expected &= set(json.loads((FOLDER / 'installed.json').read_text()))
    nodes = set('sense self limbs others engines table'.split())
    block = ibl_access.idioms_map(nodes)
    assert NAMES <= expected and expected == ibl_access.exposed_idiom_names(nodes), block
    lessons = json.loads((FOLDER / 'current_call_lessons.json').read_text())['idioms']
    by_name = {r['name']: r for r in lessons}
    for seed in SEEDS:
        lesson = by_name[seed['alias']]
        assert lesson['inputs'] in block and seed['intent'] in block
        assert run(lesson['example'])


def test_trace_and_align(run):
    result = run("""
    $경로=[table:trace]{start:"a",next:($x)=>get($g,$x,[])}
    return $경로.items >> [fn:대응시키기]{오른쪽:$roles,일치:($a,$b)=>$a.node==$b.id}
    """, g={'a': ['b', 'c', 'b'], 'b': ['a', 'd'], 'c': ['d']},
                 roles=[{'id': i} for i in 'bbdx'])
    assert [r['개수'] for r in result['items']] == [0, 2, 0, 1]
    assert result['items'][-1]['원본']['paths'][0] == ['a', 'b', 'd']
    assert result['남은오른쪽'] == [{'id': 'x'}]
    assert run('[table:trace]{start:0,next:($x)=>[$x+1],depth:2}')['unexpanded'] == [2]
    run('[table:trace]{start:0,next:($x)=>[$x+1],limit:1}', failure='ARGUMENT_CONTRACT')


def test_transitions_and_matched_reference(run):
    out = run("""
    $r=[fn:모의실행하기]{초기:1,행동:[2,0,-4,2],전이:($s,$a)=>$s+$a}
    $s=$r.items >> [fn:구간나누기]{경계:($a,$b)=>($a.후<0)!=($b.후<0)}
    $b=$s[0].기록 >> [fn:평소구하기]{기준:$base,값:($r)=>$r.후,비교:($a,$b)=>$a.단계==$b.단계}
    return {단계:$r,구간:$s,평가:$b}
    """, base=[{'단계': 1, '후': v} for v in [0, None, 2]])
    assert out['단계']['최종'] == 1
    assert [(s['시작'], s['끝']) for s in out['구간']] == [(0, 2), (2, 3), (3, 4)]
    a, b = out['평가']
    assert (a['차이'], a['평소'], a['표본수'], a['결측수']) == (2, 1, 2, 1)
    assert b['평소'] is None and b['차이'] is None
    assert run('[fn:모의실행하기]{초기:5,행동:[],전이:($s,$a)=>$s}') == {'items': [], '최종': 5}
    assert run('[] >> [fn:구간나누기]{경계:($a,$b)=>true}') == []


def test_minimum_all_positions_and_pareto_ties(run):
    result = run("""
    $해=[fn:최소화하기]{후보:[2,3,3],충족:($s)=>sum($s)>=5}
    $해.items >> [table:pareto]{score:($r)=>[-sum($r.선택),len($r.선택)]}
    """)
    assert [r['candidate']['위치'] for r in result] == [[0, 1], [0, 2]]
    assert run('[fn:최소화하기]{후보:[],충족:($s)=>true}')['최소'] == 0
    assert run('[fn:최소화하기]{후보:[1],충족:($s)=>false}')['최소'] is None
    run('[fn:최소화하기]{후보:[1,1],충족:($s)=>len($s)>0,한도:2}', failure='ASSERTION_FAILED')
    run('[table:pareto]{items:$p,score:($r)=>$r}', p=[[1, 2], [1]], failure='ARGUMENT_CONTRACT')


def test_transfer_and_counterexamples(run):
    code = """
    $개념=[fn:일반화하기]{사례:$examples,반례:$counter}
    $r=$개념 >> [fn:구체화하기]{대상:$targets}
    return {개념:$개념,적용:$r}
    """
    examples = [{'분야': f, '기준': k, '기준일치': False} for f, k in
                [('상품', '판본'), ('AI 모델', '추론 설정'), ('경제통계', '물가 기준')]]
    examples[0]['추가'] = 1
    targets = [{'분야': '진료비', '기준': '진료항목', '기준일치': v} for v in (False, True, None)]
    result = run(code, examples=examples, counter=[targets[1]], targets=targets)
    concept = result['개념']
    assert concept['조건'] == {'기준일치': False}
    assert set(concept['변수']) == {'분야', '기준'} and concept['불완전'] == ['추가']
    assert concept['반례검사'][0]['판정'] == '배제'
    assert [r['판정'] for r in result['적용']['items']] == ['일치', '불일치', '미확인']
    for counter in [targets[0], targets[2]]:
        out = run(code, examples=examples, counter=[counter], targets=targets)
        assert out['적용']['items'][0]['판정'] == '미확인'
        assert out['적용']['주의반례']
