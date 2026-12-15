"""공개 IBL로 질의하고 기존 계약과 합성한다. 실제 개인 스크립트를 실행하지 않는다."""
from contextlib import contextmanager
import json
from types import SimpleNamespace

import pytest
import boot_paths  # noqa: F401
import execution_turn
import principal
import thread_context as tc
from ibl_v2_entry import handle_request
from reusable_catalog import explicit_matches, ranked
import reusable_search as search
import reusable_usage as usage
from workflow_engine import execute_workflow_action
from test_script_operation_outcomes import ops  # noqa: F401


@contextmanager
def direct(agent='system_ai', origin='user', owner=True):
    with principal.narrow(principal.OWNER), tc.actor_context(agent, 'test-discovery-task', origin):
        token = execution_turn.enter(SimpleNamespace(), owner_turn=owner)
        try:
            yield execution_turn.current()
        finally:
            execution_turn.leave(token)


def row(sid, description=''):
    return {'id': sid, 'name': sid.partition(':')[2], 'revision': 'a' * 64, 'description': description}


def query(**kwargs):
    return execute_workflow_action('workflow', dict(op='search', query='온도', **kwargs), '.')


def fail(*args):
    raise OSError('not for display')


def test_explicit_name_only_and_no_automatic_prefix():
    rows = [{'id': name} for name in ['전화걸기', '블로그마을주간갱신', '블로그마을주간', 'AA', 'A', 'ＡＡ']]
    assert ranked('블로그마을', rows) == []
    assert explicit_matches('전화 걸기', rows)[0] == (rows[0], 'normalized')
    assert explicit_matches('블로그마을주간', rows)[0] == (rows[2], 'exact')
    assert explicit_matches('블로그마을', rows)[0][1] == 'prefix'
    assert explicit_matches('A', rows)[0] == (rows[4], 'exact')
    assert [r['id'] for r, _ in explicit_matches('AA', rows)] == ['AA', 'ＡＡ']
    for q in ('', '  ', '전화', '로그마을', '없는기능'):
        assert explicit_matches(q, rows) == []


def test_actual_script_list_contract(ops, monkeypatch):
    entry = {'file': 'check.py', 'interpreter': 'python'}
    (ops._SCRIPT_DIR / 'check.py').write_text('raise AssertionError')
    registry = {'블로그마을주간갱신': entry, '전화걸기': entry, '없는파일': {'file': 'absent.py'}}
    monkeypatch.setattr(ops, '_read_registry', lambda: registry)
    assert ops.op_list({})['count'] == 3
    assert ops.op_list({'id': '블로그마을'})['count'] == 0
    assert ops.op_list({'query': '블로그마을'})['items'][0]['id'] == '블로그마을주간갱신'
    assert ops.op_list({'query': '전화 걸기'})['items'][0]['runnable']
    assert not ops.op_list({'query': '없는파일'})['items'][0]['runnable']


@pytest.mark.parametrize('agent,origin,owner', [
    ('project', 'user', True), ('system_ai', 'scheduler', True),
    ('system_ai', 'user', False), ('system_ai', None, True)])
def test_no_lookup_before_authority(monkeypatch, agent, origin, owner):
    monkeypatch.setattr(search, '_scripts', lambda *args: pytest.fail('registry'))
    monkeypatch.setattr('workflow_store.list_workflows', lambda: pytest.fail('resolved workflow'))
    monkeypatch.setattr(search, '_functions', lambda *a: pytest.fail('lookup'))
    assert query()['denied']
    with direct(agent, origin, owner):
        assert query(agent_id='system_ai')['denied']


def test_revocation_and_restricted_context(monkeypatch):
    with direct() as turn:
        turn.context['delegation_chain'] = ['other']
        assert query()['denied']
        turn.context['delegation_chain'] = []
        turn.context['allowed_nodes'] = {'table'}
        assert query()['denied']
        turn.context['allowed_nodes'] = None
        turn.context['surface'] = 'web'
        assert query()['denied']
        turn.context['surface'] = None
        monkeypatch.setattr(search, '_scripts', lambda *args: [row('script:온도')])
        def cancel(*args):
            turn.cancel_check = lambda: True
            return []
        monkeypatch.setattr(search, '_functions', cancel)
        assert query()['denied']


def test_bounded_collisions_and_errors(monkeypatch):
    monkeypatch.setattr(search, '_scripts', lambda *args: [row('script:온도', '긴 설명' * 4000)])
    monkeypatch.setattr(search, '_functions', lambda *args: [row('fn:온도')])
    with direct():
        result = query()
        assert len(json.dumps(result, ensure_ascii=False)) <= 5000
        a, b = result['items']
        assert a['inspect'] == {'describe': ['fn:온도']}
        assert 'self:script' in b['inspect']['code'] and b['description_omitted']
        assert query(limit=1)['more_available']
        for extra in ({'history': True}, {'id': 'x'}, {'code': 'x'}, {'limit': False},
                      {'limit': 1.5}, {'limit': 0}, {'limit': 11}, {'params': {}}):
            assert query(**extra)['success'] is False
        assert search.search({'query': ' '})['success'] is False
        monkeypatch.setattr(search, '_functions', fail)
        assert query()['complete'] is False and query()['count'] == 1
        monkeypatch.setattr(search, '_scripts', fail)
        result = query()
        assert not result['success'] and 'not for display' not in str(result)


def test_known_function_and_table_operation_need_no_lookup(tmp_path, monkeypatch, installed_functions):
    import function_library
    function_library.register('배수시험', '#!ibl edition=2\n[def:배수시험]($n){return $n*2}', '배수', edition=2)

    def reject(*args, **kwargs):
        pytest.fail('아는 조합을 실행하는 데 부품 검색을 시작하지 않는다')

    monkeypatch.setattr(search, 'search', reject)
    monkeypatch.setattr(usage, 'lookup', reject)
    with direct():
        code = '$v=[fn:배수시험]{n:7}; return [{값:$v,번호:1}] >> [table:select]{columns:["값"]}'
        result = handle_request(dict(code=code, edition=2), str(tmp_path), 'system_ai')
    assert result['success'] and result['value'] == [{'값': 14}]


def test_workflow_guide_search_then_compose(tmp_path, monkeypatch, installed_functions):
    import re
    from pathlib import Path
    import function_library
    from system_tools_ibl import _execute_ibl_unified_impl

    data = Path(__file__).resolve().parents[1] / 'data'
    seeds = json.loads((data / 'idioms/legacy_port_seeds.json').read_text(encoding='utf-8'))
    seed = next(s for s in seeds if s.get('alias') == '묶어순위내기')
    function_library.register(seed['alias'], seed['ibl_code'], seed['intent'], edition=2)
    monkeypatch.setattr(search, '_scripts', lambda *args: [])
    monkeypatch.setattr('tree_recall.ready_model', lambda: None)
    guide = (data / 'guides/workflow.md').read_text(encoding='utf-8')
    section = guide.split('### 낯선 단계만 찾아 조합하기', 1)[1].split('## 저장', 1)[0]
    lookup, compose = re.findall(r'```ibl\n(.*?)\n```', section, re.S)
    rows = [{'지역': k, '매출': v} for k, v in [('가', 2), ('나', 7), ('다', 4), ('가', 8), ('라', 3)]]
    with direct():
        found = handle_request(dict(code=lookup, edition=2), str(tmp_path), 'system_ai')
        card = found['value']['items'][0]
        assert card['id'] == 'fn:묶어순위내기' and card['matched_by'] == 'terms'
        info = json.loads(_execute_ibl_unified_impl(card['inspect'], str(tmp_path), 'system_ai'))
        params = info['actions'][0]['definition']['callable_contract']['params']
        assert set(params) == {'목록', '묶음', '값열', '개수'}
        result = handle_request(dict(code=compose, edition=2, inputs={'rows': rows}), str(tmp_path), 'system_ai')
        assert result['success'] and result['value'] == [
            {'지역': '가', '합계': 10}, {'지역': '나', '합계': 7}, {'지역': '다', '합계': 4}]


def test_end_to_end_selection_and_telemetry(tmp_path, monkeypatch, installed_functions):
    import function_library
    function_library.register("온도변환시험", '#!ibl edition=2\n[def:온도변환시험]($n){return $n*2}', '온도 시험', edition=2)
    import episode_logger
    import model_result_view
    logs = []
    def record(kind, data):
        logs.append((kind, data))
        return {'event_seq': len(logs)}
    monkeypatch.setattr(episode_logger, 'record_trajectory_event', record)
    monkeypatch.setattr(search, '_scripts', lambda *args: [row('script:온도변환시험확인')])
    with direct():
        def run(code, **options):
            return handle_request(dict(code=code, edition=2, **options), str(tmp_path), 'system_ai')
        code = '[self:workflow]{op:"search", query:"온도변환시험",limit:1}'
        assert run(code, check=True)['ok']
        assert not run('[self:workflow]{op:"search"}', check=True)['ok']
        assert not run('[self:workflow]{op:"search",query:"a",limit:0}', check=True)['ok']
        assert not any(k.startswith('capability.') for k, _ in logs)
        actual = run(code)
        assert actual['success'], actual.get('error')
        assert actual['value']['more_available']
        assert actual['value']['items'][0]['id'] == 'fn:온도변환시험'
        shown = model_result_view.project_result(actual)
        assert 'inspect' in shown['value']['hint']
        assert shown['value']['items'][0]['inspect'] == {'describe': ['fn:온도변환시험']}
        assert not any(k == 'capability.invoked' for k, _ in logs)
        entries = dict(logs)
        assert entries['capability.lookup']['ibl_run'] == actual['resume']['run_id']
        assert entries['capability.projected']['confirmed_ranks'] == [1]
        assert 'query' not in entries['capability.lookup']
        projected = run('$r=' + code + ';return $r.items >> [table:select]{columns:["kind","name"]}')
        assert projected['value'] == [{'kind': 'fn', 'name': '온도변환시험'}]
        model_result_view.project_result(projected)
        assert dict(logs)['capability.projected']['confirmed_ranks'] == []
        result = run('[self:workflow]{op:"search",query:"겹치지않는문장XYZ"}')
        assert result['value']['count'] == 0 and result['value']['complete']
        assert result['value']['more_available'] is False
        assert '직접 조합' in result['value']['hint']
        monkeypatch.setattr(search, '_scripts', fail)
        partial = run(code)
        assert partial['success'] and partial['value']['warning']
        assert not partial['value']['complete'] and partial['value']['count'] == 1
        used = run('$t=[fn:온도변환시험]{n:5}; return [{v:$t}] >> [table:select]{columns:["v"]}')
        assert used['value'] == [{'v': 10}]
        assert dict(logs)['capability.invoked']['id'] == 'fn:온도변환시험'
        assert dict(logs)['capability.invoked']['feeds_invoke']


def test_optional_hint_never_replaces_contract_or_claims_partial_miss():
    matches = [(dict(row('fn:날짜', '날짜 변환'), summary={'inputs': ['text']}), 'exact')]
    body = search._bounded(matches, 3, True)
    assert 'inspect' in body.pop('hint')
    budget = len(json.dumps({'success': True, **body}, ensure_ascii=False))
    assert search._bounded(matches, 3, True, budget) == body
    assert 'hint' not in search._bounded([], 3, False)
    assert 'hint' not in query()


def test_limits_follow_nested_dependencies(monkeypatch):
    import function_store
    view = {'records': {str(i): dict(name=n, state=state, description='온도 검사', source=s, revision='rev')
                        for i, (n, s, state) in enumerate([
                            ('숨김', '[fn:내부]{}', 'active'), ('내부', '[sense:crawl]{}', 'active'),
                            ('은퇴', '', 'retired'), ('보류', '', 'hold'), ('허용', 'return 1', 'active')])}}
    monkeypatch.setattr(function_store, 'snapshot', lambda: view)
    monkeypatch.setattr('ibl_v2_store.describe_in_view', lambda allowed: lambda n: {})
    monkeypatch.setattr(search, '_scripts', lambda *args: [])
    with direct() as turn:
        turn.context['allowed_nodes'] = {'self'}
        assert [r['name'] for r in query()['items']] == ['허용']


def test_script_receipt_failure_replay_and_nested_use(monkeypatch):
    monkeypatch.setattr('ibl_dependencies.observed_script_revision', lambda sid, snapshot: snapshot['revision'])
    recorded = []
    monkeypatch.setattr(usage, '_record', lambda kind, **fields: recorded.append((kind, fields)))
    trace = [{'id': 1, 'kind': 'invoke', 'node_id': 'inside', 'parents': []},
             {'id': 2, 'kind': 'invoke', 'node_id': 'outside', 'parents': [1]}]
    runtime = SimpleNamespace(trace=trace)
    plan = SimpleNamespace(dependencies={'source_map': [{}, {'start': 20, 'end': 30,
                                                            'function_ref': {'function_id': 'owner'}}]})
    args = {'id': '온도', 'args': {'secret': 'must-not-log'}}
    usage.script(runtime, 1, args, {'scope': 'script-closure', 'revision': '1'}, 'a', True)
    usage.script(runtime, 2, args, {'scope': 'script-namespace', 'revision': '2'}, 'b', False)
    usage.executed(plan, {'resume': {'run_id': 'r'}, 'evidence': trace,
                          'source_map': {'inside': {'start': 21}, 'outside': {'start': 2}}})
    assert len(recorded) == 2 and 'must-not-log' not in str(recorded)
    assert recorded[0][1]['parent_function'] == 'owner' and recorded[0][1]['feeds_invoke']
    assert not recorded[1][1]['success'] and recorded[1][1]['parent_function'] is None


def test_script_records_actual_pinned_revision_and_failure(tmp_path, monkeypatch):
    import runtime_utils
    import yaml
    from ibl_dependencies import observed_script_revision, script_invocation_snapshot
    from ibl_v2_adapters import Adapter
    from ibl_v2_compile import compile_program
    from ibl_v2_ir import Fault
    from ibl_v2_runtime import Runtime
    from script_mutation import revision

    folder = tmp_path / 'data/scripts'
    folder.mkdir(parents=True)
    entry = {'file': 'check.py', 'description': 'temperature data'}
    (folder / entry['file']).write_text('print(1)')
    (folder / 'registry.yaml').write_text(yaml.safe_dump({'probe': entry}))
    monkeypatch.setattr(runtime_utils, 'get_base_path', lambda: tmp_path)
    contract = {'version': 1, 'params': {'id': 'Text'}, 'result': 'Number',
                'effects': ['read_external'], 'adapter': {'protocol': 'ibl-script/2'}}

    def invoke(rt, args):
        if fail_call:
            raise Fault('TEST', 'hidden')
        return 10

    spec = Adapter(contract, invoke, invocation_dependency=script_invocation_snapshot)
    plan = compile_program('[self:script]{id:"probe"}', {'self:script': spec})
    for fail_call in (False, True):
        result = Runtime(plan).run()
        records = [e['registered_call'] for e in result['evidence'] if 'registered_call' in e]
        assert len(records) == 1
        assert records[0]['success'] is not fail_call
        assert records[0]['revision'] == revision(entry, folder)
        assert records[0]['call_id']
    snap = script_invocation_snapshot({'id': 'probe'})
    (folder / entry['file']).write_text('print(2)')
    assert observed_script_revision('probe', snap) is None


def test_library_growth_keeps_static_map_and_bounded_results(monkeypatch, installed_functions):
    import function_store
    import ibl_access
    monkeypatch.setattr(search, '_scripts', lambda *a: [])
    view = function_store.snapshot()
    before = ibl_access.idioms_map(None)
    assert before
    monkeypatch.setattr('ibl_v2_store.describe_in_view', lambda allowed: lambda n: {})
    with direct():
        for count, expected, more in ((0, 0, False), (10, 3, True), (100, 3, True)):
            for i in range(count):
                name = f'격리합성검사{i}'
                view['records'][name] = dict(name=name, source='return 1', state='active',
                                             revision='rev', description='격리합성검사')
            with function_store.using(view):
                monkeypatch.setattr(ibl_access, '_idioms_cache', {'text': None})
                assert ibl_access.idioms_map(None) == before
                response = search.search({'query': '격리합성검사'})
                assert response['count'] == len(response['items']) == expected
                assert response['more_available'] is more
                assert len(json.dumps(response, ensure_ascii=False)) <= 5000
