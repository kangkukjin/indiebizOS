"""공개 예문을 통한 발견과 프로젝트의 원장 경계를 함께 검사한다."""
import json

import boot_paths  # noqa: F401
import numpy as np
import pytest

import function_library
import reusable_lessons as lessons
import reusable_search as search
from ibl_v2_entry import handle_request
from system_tools_ibl import _execute_ibl_unified_impl
from test_reusable_search import direct


@pytest.fixture
def seeded(installed_functions):
    seeds = lessons._lessons()
    assert len(seeds) >= 3
    for name, (seed, _) in seeds.items():
        function_library.register(name, seed['ibl_code'], '공개 교재에 없는 개인 설명', edition=2)
    return seeds


def describe(root, *names, code=''):
    return json.loads(_execute_ibl_unified_impl(
        dict(edition=2, code=code, describe=list(names)), str(root), 'project'))


def test_project_discovery_then_compose(tmp_path, seeded):
    with direct(agent='project'):
        assert search.search({'query': '그룹별 합계'})['denied']
        result = describe(tmp_path, 'table:groupby', 'table:sort')
        assert not result['executed']
        card, = result['related_idioms']
        assert card['via'] == ['table:groupby', 'table:sort']
        assert '개인 설명' not in str(card)
        assert card['inspect'] == {'describe': ['fn:묶어순위내기']}
        info = describe(tmp_path, *card['inspect']['describe'])
        assert 'related_idioms' not in info
        params = info['actions'][0]['definition']['callable_contract']['params']
        assert set(params) == {'목록', '묶음', '값열', '개수'}
        code = ('[fn:묶어순위내기]{목록:$rows,묶음:"팀",값열:"시간",개수:2}'
                ' >> [table:select]{columns:["팀","합계"]}')
        rows = [{'팀': k, '시간': v} for k, v in [('가', 1), ('나', 6), ('다', 2), ('가', 8)]]
        out = handle_request(dict(code=code, edition=2, inputs={'rows': rows}), str(tmp_path), 'project')
        assert out['success'] and out['value'] == [{'팀': '가', '합계': 9}, {'팀': '나', '합계': 6}]


def test_only_when_requested_and_available(tmp_path, seeded, monkeypatch):
    import model_result_view
    with direct() as turn:
        cards = describe(tmp_path, 'table:dedup', 'table:take', 'table:groupby')['related_idioms']
        assert len(cards) == 2 and len(json.dumps(cards, ensure_ascii=False)) <= 420
        assert 'related_idioms' not in describe(tmp_path, 'table:select')
        assert 'related_idioms' not in describe(tmp_path, 'table:groupby', 'fn:묶어순위내기')
        assert 'related_idioms' not in describe(tmp_path, 'table:groupby', code='return 7')
        turn.context['allowed_nodes'] = {'self'}
        base = describe(tmp_path, 'table:groupby')
        assert 'related_idioms' not in base
        turn.context['allowed_nodes'] = None
        monkeypatch.setattr(model_result_view, 'MAX_LIMIT', base['_display']['max_chars'])
        assert describe(tmp_path, 'table:groupby') == base


def test_no_catalog_access_outside_owner_turn(tmp_path, monkeypatch):
    import function_store

    def reject():
        pytest.fail('교재 추천을 위해 원장을 읽을 수 없다')

    monkeypatch.setattr(function_store, 'snapshot', reject)
    for options in [{'owner': False}, {'origin': 'scheduler'}, {'origin': None}]:
        with direct(**options):
            assert 'related_idioms' not in describe(tmp_path, 'table:groupby')


def test_revised_or_retired_definition_loses_both_hints(tmp_path, seeded, monkeypatch):
    import function_store
    name = '묶어순위내기'
    view = function_store.snapshot()
    record = next(r for r in view['records'].values() if r['name'] == name)
    monkeypatch.setattr(function_store, 'snapshot', lambda: view)
    with direct():
        assert 'related_idioms' in describe(tmp_path, 'table:groupby')
        record['state'] = 'retired'
        assert 'related_idioms' not in describe(tmp_path, 'table:groupby')
        record.update(state='active', source='[def:묶어순위내기](){return 1}')
        assert 'related_idioms' not in describe(tmp_path, 'table:groupby')
        row = {'name': name}
        lessons.add_examples([row], {name: record['source']})
        assert 'example_intent' not in row


def test_example_only_in_explicit_semantic_ranking(seeded, monkeypatch):
    import tree_recall
    name = '묶어순위내기'
    query = '판매 내역을 지역별로 모아 상위 세 곳만'
    example = seeded[name][1]['intent']

    class Model:
        def encode(self, texts, **kwargs):
            vectors = {example: [1., 0.], query: [1., 0.], '유사한 주제': [0.6, -0.8]}
            return np.array([vectors.get(t, [0., 1.]) for t in texts])

    model = Model()
    monkeypatch.setattr(tree_recall, 'ready_model', lambda: model)
    monkeypatch.setattr(search, '_scripts', lambda *args: [])
    with direct():
        found = search.search({'query': query})
        assert found['complete']
        card, = found['items']
        assert card['id'] == 'fn:' + name and card['matched_by'] == 'semantic'
        assert example not in str(card)
        assert not search.search({'query': '유사한 주제'})['items']
        assert search.search({'query': name})['items'][0]['matched_by'] == 'exact'
        monkeypatch.setattr(tree_recall, 'ready_model', lambda: None)
        assert not search.search({'query': query})['items']
