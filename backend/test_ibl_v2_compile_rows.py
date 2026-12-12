"""Declared row outputs compose independently of their input arity (L32-1)."""
import boot_paths  # noqa: F401
import json
import runpy
from pathlib import Path
import pytest

from ibl_v2_adapters import Adapter, load_registry
from ibl_v2_compile import compile_program
from ibl_v2_entry import handle_request
from ibl_v2_runtime import Runtime


@pytest.mark.parametrize('producer,expected', [
    ('[table:join]{left:[{id:"a",n:2}],right:[{id:"a",x:3}],on:"id"}',
     [{'id': 'a', 'n': 2, 'x': 3}]),
    ('[table:union]{inputs:[[{id:"a"}],[{id:"b"}]]}',
     [{'id': 'a'}, {'id': 'b'}]),
    ('[table:merge]{inputs:[[{id:"a",x:2}],[{id:"a",y:3}]],by:"id"}',
     [{'id': 'a', 'x': 2}]),
    ('[table:join]{left:[],right:[],on:"id"}', []),
])
@pytest.mark.parametrize('consumer', [
    '[table:each]{return $it}', '[table:select]{columns:["id"]}',
    '[table:sort]{by:"id"}',
])
def test_multi_input_row_producers_compose(tmp_path, producer, expected, consumer):
    registry = load_registry(str(tmp_path))
    code = producer + ' >> ' + consumer
    plan = compile_program(code, registry)
    assert not plan.issues, plan.issues
    out = Runtime(plan).run()
    assert out['success'] and out['source_complete'], out
    if 'select' in consumer:
        expected = [{'id': r['id']} for r in expected]
    assert out['value'] == expected


def test_output_refinement_uses_declaration_not_an_action_name():
    contract = {'version': 1, 'params': {}, 'required': [],
                'result': 'Record', 'effects': ['pure'],
                'analysis': {'flow': {'emits': 'items'}}}
    registry = {'fixture:rows': Adapter(contract, lambda rt, a: {'items': [{'n': 3}]})}
    plan = compile_program('[fixture:rows] >> [table:each]{return $it.n}', registry)
    assert not plan.issues, plan.issues
    assert Runtime(plan).run()['value'] == [3]


@pytest.mark.parametrize('result,body', [
    ('Record', {'count': 2}),
    ({'items': 'Number'}, {'items': 2}),
])
def test_non_rows_and_conflicting_declared_items_still_rejected(result, body):
    contract = {'version': 1, 'params': {}, 'required': [],
                'result': result, 'effects': ['pure']}
    if isinstance(result, dict):
        contract['analysis'] = {'flow': {'emits': 'items'}}
    registry = {'fixture:value': Adapter(contract, lambda rt, a: body)}
    plan = compile_program('[fixture:value] >> [table:each]{return $it}', registry)
    assert any(issue['code'] == 'TYPE' for issue in plan.issues)


def test_declared_rows_do_not_hide_runtime_shape_failure():
    contract = {'version': 1, 'params': {}, 'required': [],
                'result': 'Record', 'effects': ['pure'],
                'analysis': {'flow': {'emits': 'items'}}}
    registry = {'fixture:rows': Adapter(contract, lambda rt, a: {'count': 2})}
    plan = compile_program('[fixture:rows] >> [table:each]{return $it}', registry)
    assert not plan.issues, plan.issues
    out = Runtime(plan).run()
    assert not out['success']
    assert out['diagnostic']['code'] == 'TYPE_CONTRACT'



@pytest.fixture
def no_observations(monkeypatch):
    """관측 원장은 저장소 밖 실행 기록이다 — 선언만으로 해소되는지 본다."""
    import ibl_typecheck
    monkeypatch.setattr(ibl_typecheck, 'catalog_entry', lambda *a, **k: None)


@pytest.mark.parametrize('code', [
    '[self:notebook]{op:"search", query:"x"} >> [table:select]{columns:["text"]}',
    '[self:notebook]{op:"search", query:"x"} >> [table:each]{return $it}',
    '[sense:book]{query:"x"} >> [table:take]{n:3}',
    '[sense:weather]{city:"수원"} >> [table:filter]{where:($r)=>true}',
])
def test_vocabulary_row_declaration_composes_without_observation(tmp_path, no_observations, code):
    plan = compile_program(code, load_registry(str(tmp_path)))
    assert not plan.issues, plan.issues


@pytest.mark.parametrize('code', [
    '[self:limb]{op:"register"} >> [table:select]{columns:["a"]}',
    '[self:blog]{op:"stats"} >> [table:select]{columns:["a"]}',
    '[self:time] >> [table:select]{columns:["a"]}',
    '[def:f]($o) { return [self:blog]{op:$o} >> [table:select]{columns:["a"]} }\n[fn:f]{o:"search"}',
])
def test_non_row_or_undetermined_ops_stay_rejected(tmp_path, no_observations, code):
    plan = compile_program(code, load_registry(str(tmp_path)))
    if '[fn:f]{o:"search"}' in code:
        # A selector passed through a function is now a known specialization,
        # just like the same literal at the direct call site.
        assert not plan.issues, plan.issues
        assert plan.result_type.kind == 'List'
    else:
        assert any(i['code'] == 'TYPE' for i in plan.issues), plan.issues


def test_scalar_observation_overrides_row_declaration(tmp_path, monkeypatch):
    import ibl_typecheck
    monkeypatch.setattr(ibl_typecheck, 'catalog_entry',
                        lambda *a, **k: {'kind': 'scalar', 'keys': ['answer']})
    plan = compile_program('[self:notebook]{op:"search", query:"x"} >> [table:select]{columns:["a"]}',
                           load_registry(str(tmp_path)))
    assert any(i['code'] == 'TYPE' for i in plan.issues), plan.issues


def test_row_declaration_is_static_and_runtime_still_checks_rows():
    contract = {'version': 1, 'params': {}, 'required': [], 'result': 'Record',
                'effects': ['pure'], 'adapter': {'protocol': 'legacy-envelope', 'value_path': ''},
                'analysis': {'row_ops': True}}
    registry = {'fixture:rows': Adapter(contract, lambda rt, a: {'count': 2})}
    plan = compile_program('[fixture:rows] >> [table:each]{return $it}', registry)
    assert not plan.issues, plan.issues
    out = Runtime(plan).run()
    assert not out['success'] and out['diagnostic']['code'] == 'TYPE_CONTRACT', out
    registry = {'fixture:rows': Adapter(contract, lambda rt, a: {'items': [{'n': 3}], 'count': 1})}
    out = Runtime(compile_program('[fixture:rows] >> [table:each]{return $it.n}', registry)).run()
    assert out['success'] and out['value'] == [3], out


@pytest.mark.parametrize('flag', [False, True])
@pytest.mark.parametrize('consumer,expected', [
    ('[table:select]{columns:["n"]}', [{'n': 2}]),
    ('[table:filter]{where:($r)=>$r.n>0}', [{'n': 2}]),
    ('[table:sort]{by:"n"}', [{'n': 2}]),
    ('[table:take]{n:1}', [{'n': 2}]),
    ('[table:compute]{set:($r)=>{n:$r.n+1}}', [{'n': 3}]),
    ('[table:each]{return $it.n}', [2]),
])
def test_branch_list_and_envelope_share_row_consumers(tmp_path, flag, consumer, expected):
    code = ('$rows=[{n:2}]\n[if:$flag]{$rows={items:[{n:2}],count:1}}\n'
            'return $rows >> ' + consumer)
    plan = compile_program(code, load_registry(str(tmp_path)), {'flag': flag})
    assert not plan.issues, plan.issues
    out = Runtime(plan, {'flag': flag}).run()
    assert out['success'] and out['value'] == expected, out


@pytest.mark.parametrize('bad', ['{count:2}', '{items:3}', 'null', '7', '"rows"'])
@pytest.mark.parametrize('consumer', [
    '[table:each]{return $it.n}', '[table:select]{columns:["n"]}',
])
def test_non_row_branch_rejected_before_any_effect(tmp_path, bad, consumer):
    calls = []
    registry = load_registry(str(tmp_path))
    registry['fixture:effect'] = Adapter(
        {'version': 1, 'params': {}, 'result': 'Number', 'effects': ['write_external']},
        lambda *_: calls.append(True) or 1)
    code = ('[fixture:effect]\n$rows=[{n:2}]\n[if:$flag]{$rows=' + bad + '}\n'
            'return $rows >> ' + consumer)
    from ibl_v2_types import BOOL
    plan = compile_program(code, registry, input_types={'flag': BOOL})
    assert any(i['code'] == 'TYPE' for i in plan.issues), plan.report()
    out = Runtime(plan, {'flag': False}).run()
    assert not out['executed'] and not calls
    assert not compile_program(code, registry, {'flag': False}).issues
    assert compile_program(code, registry, {'flag': True}).issues


@pytest.mark.parametrize('empty', ['[]', '{items:[]}'])
def test_branch_empty_rows_preserve_element_type(tmp_path, empty):
    from ibl_v2_types import declared, compatible
    registry = load_registry(str(tmp_path))
    code = ('$rows=' + empty + '\n[if:$flag]{$rows={items:[{n:2}]}}\n'
            'return $rows >> [table:each]{return $it.n + 1}')
    for flag, expected in [(False, []), (True, [3])]:
        plan = compile_program(code, registry, {'flag': flag})
        assert not plan.issues, plan.issues
        assert compatible(plan.result_type, declared('List<Number>'))
        out = Runtime(plan, {'flag': flag}).run()
        assert out['success'] and out['value'] == expected, out


def test_branch_row_flow_survives_legacy_transform(tmp_path):
    registry = load_registry(str(tmp_path))
    source = ('$rows=[{n:2}]\n[if:$flag]{$rows={items:[{n:3}]}}\n'
              '$unique=$rows >> [table:dedup]{by:"n"}\n'
              'return $unique >> [table:each]{return $it.n + 1}')
    for flag, expected in [(False, [3]), (True, [4])]:
        plan = compile_program(source, registry, {'flag': flag})
        assert not plan.issues, plan.issues
        assert str(plan.result_type) == 'List<Number>'
        out = Runtime(plan, {'flag': flag}).run()
        assert out['success'] and out['value'] == expected, out


@pytest.mark.system
def test_round32_whole_program_and_missing_source(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / 'docs/experiments/long_sentence_imagination/round_32'
    runpy.run_path(str(fixture / 'harness/prepare.py'))['generate'](tmp_path)
    code = (fixture / 'drafts/main_repaired.ibl').read_text()
    for variant in ['base', 'missing']:
        folder = tmp_path / 'out' / variant
        result = handle_request({'code': code, 'origin': 'training',
                                 'inputs': {'source': str(tmp_path / 'source' / variant),
                                            'out': str(folder)}}, str(tmp_path))
        assert result['success'], result
        actual = json.loads((folder / 'result.json').read_text())
        expected = json.loads((tmp_path / 'oracle' / f'{variant}.json').read_text())
        assert actual['rows'] == expected['rows']
        assert actual['events'] == expected['events']
        assert actual['missing_sites'] == (['부산'] if variant == 'missing' else [])
        report = (folder / 'report.md').read_text()
        assert '서울: 기초 6000, 이동 595, 마감 6595' in report
        if variant == 'missing':
            assert not result['source_complete']
            assert '부산: 기초 6000, 이동 미확인, 마감 미확인; 누락 true' in report
        else:
            assert result['source_complete']


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


def test_all_derived_vocabulary_row_declarations_resolve_without_observations(tmp_path, no_observations):
    """현재 설치 사전 전체의 op 선언을 대조한다. 실제 핸들러 실행을 증명하지는 않는다."""
    from ibl_v2_adapters import declared_rows_result
    from ibl_v2_types import declared
    checked = 0
    for key, adapter in load_registry(str(tmp_path)).items():
        contract = adapter.contract
        if 'row_ops' not in (contract.get('analysis') or {}):
            continue
        if ((contract.get('adapter') or {}).get('protocol') != 'legacy-envelope'
                or declared(contract['result']).kind != 'Record'):
            continue  # 명시적 List와 script 판본은 기존 전용 해소 계약을 따른다.
        row_ops = contract['analysis']['row_ops']
        for op in (contract.get('enums') or {}).get('op') or [None]:
            base = declared(contract['result'])
            actual = declared_rows_result(contract, {'op': op} if op is not None else {}, base)
            expected = row_ops is True or isinstance(row_ops, list) and op in row_ops
            if expected:
                assert dict(actual.fields)['items'].kind == 'List', (key, op, actual)
            else:
                assert actual == base, (key, op, actual)
            checked += 1
    assert checked > 0


def test_read_document_and_search_rows_are_distinct_before_execution(tmp_path, monkeypatch):
    """ep7513. The document and the search both succeeded before a bad field access."""
    import ibl_typecheck
    from dataclasses import replace

    registry = load_registry(str(tmp_path))
    calls = []
    def saved(rt, args):
        calls.append(args['op'])
        return {'text': '원문'} if args['op'] == 'read' else {'items': [{'text': '발췌'}]}

    # A stale observation cannot add items to a closed document.
    monkeypatch.setattr(ibl_typecheck, 'catalog_entry',
                        lambda *a, **kw: {'kind': 'items', 'keys': ['text']})
    registry['self:notebook'] = replace(registry['self:notebook'], run=saved)
    prefix = ('$p="p"; $v="v"; $a=[self:notebook]{op:"read",project_ref:$p,version_ref:$v};'
              '$b=[self:notebook]{op:"search",project_ref:$p,query:"q"};')
    bad = Runtime(compile_program(prefix + 'return [keys($a),$a.items[:2],$b.items]', registry)).run()
    assert not bad['executed'] and not calls
    assert any(e['code'] == 'MISSING_FIELD' and 'text' in e['message'] for e in bad['issues'])
    good = Runtime(compile_program(prefix + 'return [$a.text,$b.items[0].text]', registry)).run()
    assert good['success'] and good['value'] == ['원문', '발췌'], good
    assert calls == ['read', 'search']
    for field in ['raw_path', 'locator_spans', 'blocks', 'next_cursor']:
        assert not compile_program(prefix + 'return $a.' + field, registry).issues
