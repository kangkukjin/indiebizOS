"""명시 검색의 의미 후보는 권한·판본·호출·상시 소개의 경계를 넘지 않는다."""
import json
import threading

import boot_paths  # noqa: F401
import numpy as np
import pytest
import tree_recall
import reusable_purpose as rp
import reusable_search as search
from reusable_catalog import explicit_matches
from test_reusable_search import direct, row

QUERY = '여러 측정값을 한 단위로 바꾸기'
DESC = '온도 환산'


class Encoder:
    def __init__(self):
        self.texts = []

    def encode(self, texts, **kwargs):
        self.texts.extend(texts)
        return np.array([[1., 0.] if text == QUERY or DESC in text else [0., 1.] for text in texts])


@pytest.fixture
def encoder(monkeypatch):
    model = Encoder()
    monkeypatch.setattr(tree_recall, 'ready_model', lambda: model)
    return model


def test_names_prefixes_and_implicit_search_do_not_expand(encoder):
    rows = [row('fn:AAAB', DESC), row('script:AAAB', DESC)]
    for q in ['AAA', 'ＡＡＡＢ', 'AA AB', 'fn:AAAB', 'a', 'ABC']:
        assert rp.Purpose(q).matches(rows) == explicit_matches(q, rows)
    assert explicit_matches(QUERY, rows) == []
    assert not encoder.texts


def test_current_description_cache_model_change_and_revocation(encoder, monkeypatch):
    entry = row('fn:작업', DESC)
    assert rp.Purpose(QUERY).matches([entry]) == [(entry, 'semantic')]
    assert rp.Purpose(QUERY).matches([entry]) == [(entry, 'semantic')]
    assert encoder.texts.count(QUERY) == 2 and encoder.texts.count('작업 ' + DESC) == 1
    changed = dict(entry, revision='next', description='분류')
    assert not rp.Purpose(QUERY).matches([changed])
    assert not rp.Purpose(QUERY).matches([])
    other = Encoder()
    monkeypatch.setattr(tree_recall, 'ready_model', lambda: other)
    rp.Purpose(QUERY).matches([entry])
    assert '작업 ' + DESC in other.texts
    monkeypatch.setattr(tree_recall, 'ready_model', lambda: None)
    assert not rp.Purpose(QUERY).matches([entry])


def test_optional_unavailable_failure_and_useful_terms_survive(encoder, monkeypatch):
    rows = [row('fn:작업', DESC), row('script:검사', '여러 측정값을 검사한다')]
    before = explicit_matches(QUERY, rows)
    assert before == [(rows[1], 'terms')]
    assert rp.Purpose(QUERY).matches(rows) == before + [(rows[0], 'semantic')]
    monkeypatch.setattr(encoder, 'encode', lambda *a, **k: 1 / 0)
    failed = rp.Purpose(QUERY)
    assert failed.matches(rows) == before and failed.status == 'failed'
    monkeypatch.setattr(tree_recall, 'ready_model', lambda: None)
    unavailable = rp.Purpose(QUERY)
    assert unavailable.matches(rows) == before and unavailable.status == 'unavailable'


def test_embedding_timeout_and_competition_only_return_lexical(encoder, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = encoder.encode

    def slow(*a, **kw):
        entered.set()
        release.wait(5)
        return original(*a, **kw)

    monkeypatch.setattr(encoder, 'encode', slow)
    monkeypatch.setattr(rp, 'WAIT_SECONDS', 0.03)
    rows = [row('fn:변환', DESC)]
    try:
        first = rp.Purpose(QUERY)
        assert first.matches(rows) == [] and first.status == 'budget'
        assert entered.wait(1)
        busy = rp.Purpose(QUERY)
        assert busy.matches(rows) == [] and busy.status == 'budget'
    finally:
        release.set()
        assert rp._slot.acquire(timeout=2)
        rp._slot.release()


def test_restricted_candidates_never_reach_encoder(encoder, monkeypatch):
    import function_store
    entries = [('제한', '[fn:파일]{}', 'active'), ('파일', '[sense:crawl]{}', 'active'),
               ('과거', 'return 1', 'retired'), ('정상', 'return 1', 'active')]
    view = {'records': {str(i): dict(name=n, state=state, description=DESC, source=s, revision='rev')
                        for i, (n, s, state) in enumerate(entries)}}
    monkeypatch.setattr(function_store, 'snapshot', lambda: view)
    monkeypatch.setattr('ibl_v2_store.describe_in_view', lambda allowed: lambda n: {})
    monkeypatch.setattr(search, '_scripts', lambda *a: [])
    with direct(agent='project'):
        assert search.search({'query': QUERY})['denied']
    assert not encoder.texts
    with direct() as turn:
        turn.context['allowed_nodes'] = {'self'}
        out = search.search({'query': QUERY})
        assert [r['name'] for r in out['items']] == ['정상']
        assert encoder.texts == [QUERY, '정상 ' + DESC]
        monkeypatch.setattr(search, '_scripts', lambda *args: turn.context.update(allowed_nodes={'sense'}) or [])
        assert search.search({'query': QUERY})['denied']


def test_purpose_lookup_then_use_found_function_in_new_program(encoder, installed_functions, monkeypatch, tmp_path):
    import episode_logger
    import function_library
    from ibl_v2_entry import handle_request

    function_library.register('계산K7', '#!ibl edition=2\n[def:계산K7]($n){return $n*2}', DESC, edition=2)
    logs = []
    monkeypatch.setattr(episode_logger, 'record_trajectory_event',
                        lambda k, d: logs.append((k, d)) or {'event_seq': len(logs)})
    monkeypatch.setattr(search, '_scripts', lambda *a: [])
    with direct():
        def run(code):
            return handle_request(dict(code=code, edition=2), str(tmp_path), 'system_ai')
        result = run('[self:workflow]{op:"search",query:"' + QUERY + '"}')
        assert result['success'] and result['value']['count'] == 1
        found = result['value']['items'][0]
        assert found['id'] == 'fn:계산K7' and found['matched_by'] == 'semantic'
        event = dict(logs)['capability.lookup']
        assert event['purpose_status'] == 'ok' and event['matched_by'] == ['semantic']
        assert QUERY not in json.dumps(event, ensure_ascii=False)
        assert 'capability.invoked' not in dict(logs)
        from system_tools_ibl import _execute_ibl_unified_impl
        info = json.loads(_execute_ibl_unified_impl(found['inspect'], str(tmp_path), 'system_ai'))
        assert 'n' in info['actions'][0]['definition']['callable_contract']['params']
        out = run('$t=[' + found['id'] + ']{n:7};return [{v:$t,k:1}] >> [table:select]{columns:["v"]}')
        assert out['value'] == [{'v': 14}]
        assert dict(logs)['capability.invoked']['id'] == found['id']


def test_bad_describe_guides_only_the_authorized_reader_without_executing(monkeypatch, encoder):
    from system_tools_ibl import _execute_ibl_unified_impl

    def reject(*a, **kw):
        pytest.fail("설명 실패는 검색·실행을 시작하지 않는다")

    monkeypatch.setattr(search, '_scripts', reject)
    monkeypatch.setattr('ibl_v2_entry.handle_request', reject)

    def failed():
        response = json.loads(_execute_ibl_unified_impl(
            {"edition": 2, "describe": ["script:모르는이름", "fn:모르는이름"], "code": "return 1"}, "."))
        assert not response['success'] and not response['executed']
        return response['descriptions']

    with direct():
        script, function = failed()
        assert '[self:script]' in script['hint'] and 'op:"list"' in script['hint']
        assert '[self:workflow]' in function['hint'] and '모르는이름' not in function['hint']
        assert not encoder.texts
    with direct(agent="project"):
        assert all('hint' not in item for item in failed())


def test_no_cross_registry_cache_or_word_limit_leak(encoder, monkeypatch):
    import reusable_usage
    monkeypatch.setattr(reusable_usage, 'lookup', lambda *a, **kw: None)
    monkeypatch.setattr(search, '_scripts', lambda purpose, cap: [
        r for r, _ in purpose.matches([row('script:K7', DESC)])])
    monkeypatch.setattr(search, '_functions', lambda purpose, allowed, cap: [
        r for r, _ in purpose.matches([row('fn:K7', DESC), row('fn:다른것', '행성운동')])])
    with direct():
        out = search.search({'query': QUERY, 'limit': 1})
        assert out['more_available'] and out['items'][0]['id'] == 'fn:K7'
        assert encoder.texts.count(QUERY) == 1
        assert encoder.texts.count('K7 ' + DESC) == 1
        out = search.search({'query': QUERY})
        assert [r['id'] for r in out['items']] == ['fn:K7', 'script:K7']
        assert 'describe' in out['items'][0]['inspect'] and 'self:script' in out['items'][1]['inspect']['code']
        assert len(json.dumps(out, ensure_ascii=False)) <= 5000
