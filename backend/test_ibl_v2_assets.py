"""Edition migration, old vocabulary bridges and function registration round trips."""
import json
import sqlite3
from pathlib import Path
import sys

import boot_paths  # noqa: F401
import pytest

from ibl_edition import source_edition, program_hash
from ibl_v2_entry import handle_request


class _Functions:
    """함수 원장에 등록하고 그 판본의 실적을 읽는 시험용 손잡이."""

    def add(self, code, name, intent='검증용 순수 목록 계산'):
        from function_library import register
        try:
            register(name, code, intent)
        except Exception:
            return 0
        return 1

    def find(self, name):
        import function_store
        from capability_history import function_statistics
        row = function_store.resolve(name)
        if row is None:
            return None
        return {**row, **function_statistics(function_store.reference(row))}


@pytest.fixture
def memory(tmp_path, monkeypatch):
    import workflow_store
    workflows = tmp_path / 'workflows'
    workflows.mkdir()
    monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: workflows)
    return _Functions()


def test_new_registration_excludes_old_edition_and_executes_native(memory):
    old = '$return = $목록 >> [table:take]{n:$개수}'
    new = '#!ibl edition=2\n[def:앞부분]($목록,$개수=1){$목록 >> [table:take]{n:$개수}}'
    assert memory.add(old, '앞부분') == 0 and memory.add(new, '앞부분') == 1
    assert memory.find('앞부분')['source'] == new
    result = handle_request({'edition': 2, 'code': '[fn:앞부분]{목록:["007",2]}'})
    assert result['success'] and result['value'] == ['007'], result
    assert memory.find('앞부분')['success_count'] == 1


def test_native_local_override_does_not_credit_stored_function(memory):
    code = '#!ibl edition=2\n[def:값](){return 1}'
    assert memory.add(code, '값') == 1
    result = handle_request({'edition': 2, 'code': '[def:값](){return 2}\n[fn:값]{}'})
    assert result['value'] == 2
    assert memory.find('값')['success_count'] == 0


@pytest.mark.parametrize('check', [True, False])
def test_legacy_function_cannot_be_registered_or_called(memory, check, monkeypatch):
    import ibl_engine
    monkeypatch.setattr(ibl_engine, 'execute_ibl', lambda *a, **k: pytest.fail('effect'))
    code = '$return = $목록 >> [table:take]{n:$개수}'
    assert memory.add(code, '예전앞부분') == 0
    result = handle_request({'edition': 2, 'code': '[fn:예전앞부분]{목록:[],개수:1}', 'check':check})
    assert not result.get('success', result.get('ok', False)) and not result['executed']


def test_native_pipe_receiver_rejects_collision_and_missing_argument(memory):
    code = '#!ibl edition=2\n[def:앞부분]($목록,$개수){return $목록 >> [table:take]{n:$개수}}'
    assert memory.add(code, '앞부분') == 1
    result = handle_request({'edition': 2, 'code': '[{id:"007"},{id:"b"}] >> [fn:앞부분]{개수:1}'})
    assert result['success'] and result['value'] == [{'id':'007'}]
    for code, issue in [('[] >> [fn:앞부분]{목록:[],개수:1}', 'PIPE_COLLISION'),
                        ('[fn:앞부분]{개수:1}', 'MISSING_ARGUMENT')]:
        out = handle_request({'edition': 2, 'code': code, 'check':True})
        assert any(i['code'] == issue for i in out['issues'])


def test_health_query_declared_options_reach_handler(memory, monkeypatch):
    import ibl_engine
    seen = []
    def execute(request, *args, **kwargs):
        seen.append(request['params'])
        return {'success': True, 'items': [{'person': request['params']['person']}]}
    monkeypatch.setattr(ibl_engine, 'execute_ibl', execute)
    result = handle_request({'edition': 2, 'code':
        '[self:health]{op:"query",query_type:"summary",person:"가족",days:365,'
        'include_images:false,active_only:true}'})
    assert result['success'], result
    assert seen[0]['person'] == '가족' and seen[0]['days'] == 365
    assert seen[0]['active_only'] is True
    bad = handle_request({'edition': 2, 'check': True,
                          'code': '[self:health]{op:"query",persno:"가족"}'})
    assert any(i['code'] == 'UNKNOWN_ARGUMENT' for i in bad['issues'])


def test_member_legacy_library_rejected_before_tools():
    from ibl_member_library import library, definitions
    from ibl_v2_ir import Fault
    with library('[def:앞부분]{$return = $목록 >> [table:take]{n:$개수}}'):
        with pytest.raises(Fault) as error:
            definitions()
        assert error.value.code=='LIBRARY_FORMAT'


def test_legacy_fixture_changes_cannot_enable_execution(memory, monkeypatch):
    from test_function_support import use_legacy
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    from ibl_v2_store import definitions
    codes = {'옛것':'$return = $목록 >> [table:take]{n:1}'}
    use_legacy(monkeypatch, lambda: codes)
    for changed in [False, True]:
        if changed:
            codes['옛것'] = codes['옛것'].replace('n:1','n:2')
        result = handle_request({'edition':2,'code':'[fn:옛것]{목록:[]}'})
        assert not result['success'] and not result['executed']
        assert 'FUNCTION' in str(result)


def test_declared_handler_bridge_keeps_whole_record_and_does_not_pipe_guess(memory, monkeypatch):
    import ibl_engine
    calls = []
    def execute(request, *a, **k):
        calls.append(request)
        return {'items': [{'id': '007'}], 'source': 'fixture'}
    monkeypatch.setattr(ibl_engine, 'execute_ibl', execute)
    result = handle_request({'edition': 2, 'code': '$r=[sense:search]{query:"literal $x"}\nreturn $r'})
    assert result['value'] == {'items': [{'id': '007'}], 'source': 'fixture'}
    assert calls[0]['params']['query'] == 'literal $x'
    bad = handle_request({'edition': 2, 'code': '[] >> [sense:search]{query:"x"}', 'check': True})
    assert bad['status'] == 'invalid'
    typo = handle_request({'edition': 2, 'code': '[sense:search]{qurey:"x"}', 'check': True})
    assert typo['status'] == 'invalid'


def test_core_router_declared_params_remain_explicit_runtime_boundaries(memory, monkeypatch):
    import ibl_engine
    seen = []
    def execute(request, *a, **k):
        seen.append(request)
        return {'success': True, 'items': []}
    monkeypatch.setattr(ibl_engine, 'execute_ibl', execute)
    checked = handle_request({'edition': 2, 'code': '[others:ask]{to:"fixture",message:"x"}', 'check': True})
    assert checked['status'] == 'incomplete' and seen == []
    result = handle_request({'edition': 2, 'code': '[others:ask]{to:"fixture",message:"x"}'})
    assert result['success'] and seen[0]['params']['message'] == 'x'
    assert seen[0]['params']['to'] == 'fixture'
    private = handle_request({'edition': 2, 'code': '[others:ask]{_prev_result:{},message:"x"}', 'check': True})
    assert private['status'] == 'invalid'


def test_bridge_errors_and_large_values_are_not_success(memory, monkeypatch):
    import ibl_engine
    monkeypatch.setattr(ibl_engine, 'execute_ibl', lambda *a, **k: {'success': False, 'error': 'denied', 'denied': True})
    result = handle_request({'edition': 2, 'code': '[sense:search]{query:"x"} ?? {fallback:true}'})
    assert not result['success'] and result['diagnostic']['kind'] == 'permission'
    result = handle_request({'edition': 2, 'code': '[sense:search]{query:9007199254740993}'})
    assert not result['success'] and any(i['code'] == 'TYPE' for i in result['issues'])


def test_compiler_gate_rejects_unbound_v2_and_accepts_explicit_function(memory):
    from ibl_signature_slot import signature_of
    assert memory.add('#!ibl edition=2\n[def:g](){return $missing}', 'g') == 0
    assert memory.add('#!ibl edition=2\n[def:f]($x){return $x}', 'f') == 1
    assert signature_of(memory.find('f')['source']) == 'x'


def test_corpus_distinguishes_identical_text_editions_and_joins_trajectory(tmp_path, monkeypatch):
    import episode_logger as el
    from system_tools_ibl import _execute_ibl_unified
    path = tmp_path / 'pulse.db'
    def connection():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn
    monkeypatch.setattr(el, '_get_db', connection)
    el._ensure_episode_tables()
    import hashlib
    old_hash = hashlib.sha256(b'return 3').hexdigest()
    with connection() as conn:
        conn.execute("INSERT INTO ibl_code_corpus(code_sha256,code,code_chars,first_seen,last_seen,edition) VALUES(?,?,?,?,?,?)",
                     (old_hash, 'return 3', 8, 'historical', 'historical', 1))
    assert el.record_ibl_code('return 3', False, edition=1) is False
    with el.trajectory_scope(task_id='edition-test'):
        _execute_ibl_unified({'edition': 2, 'code': 'return 3'}, str(tmp_path))
    with connection() as conn:
        rows = conn.execute('SELECT edition,code_sha256 FROM ibl_code_corpus ORDER BY edition').fetchall()
        started = [json.loads(r[0]) for r in conn.execute("SELECT data FROM trajectory_event WHERE kind='ibl.started'")]
    assert [r['edition'] for r in rows] == [1, 2]
    assert rows[0]['code_sha256'] != rows[1]['code_sha256']
    assert started[-1]['code_sha256'] == rows[1]['code_sha256'] == program_hash('return 3', 2)


def test_reviewed_seeds_compile_and_native_translations_agree(memory):
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    root = Path(__file__).resolve().parents[1]
    examples = json.loads((root / 'data/idioms/ibl_v2_seeds.json').read_text())
    for ex in examples:
        if ex.get('alias'):
            assert memory.add(ex['ibl_code'], ex['alias'], ex.get('intent', '')) == 1, ex['alias']
    registry = load_registry()
    for ex in examples:
        if not ex.get('alias'):
            result = Runtime(compile_program(ex['ibl_code'], registry)).run()
            assert result['success'], result
    for count in [0, 1, 3]:
        data = [{'id': '007', 'n': 4}, {'id': 'b', 'n': 2}]
        result = handle_request({'edition': 2, 'code': '[fn:열추려보기]{목록:$rows,열:["id"],개수:$n}',
                                 'inputs': {'rows': data, 'n': count}})
        assert result['value'] == [{'id': r['id']} for r in data][:count]
    result = handle_request({'edition': 2, 'code': '[fn:정렬해추리기]{목록:[{n:2},{n:4}],기준:"n",내림차순:true,개수:1,열:["n"]}'})
    assert result['value'] == [{'n': 4}], result


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
