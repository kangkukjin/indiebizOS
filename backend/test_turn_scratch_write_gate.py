"""평소 턴의 ~turn 쓰기가 몸의 쓰기 관문을 지난다 (에피소드 6756).

기존 시험은 턴 작업 폴더를 몸 밖(tmp)에 두거나 수리 그랜트를 켜 두었다. 그래서 그랜트 없는 턴이
몸 안의 data/script_runs/transient/<턴>/work 에 쓰는 운영 경로를 한 번도 돌지 않았고, 관문의
둘째 검사가 그 폴더를 '실행 영수증'으로 거절하는 결함이 2026-11-23~28 운영에서만 드러났다.
"""
import json
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
from test_repair_staging import _load_handler, _make_repo


@pytest.fixture
def ordinary_turn(tmp_path, monkeypatch):
    """수리 그랜트·수리 사본 없이, 주인의 평소 업무 턴이 몸 안의 작업 폴더를 쓴다."""
    import execution_turn
    from script_workspace import request_scope, workspace
    from thread_context import actor_context
    from tool_context import ToolContext
    repo = _make_repo(tmp_path / 'repo')
    (repo / 'frontend').mkdir()  # 관문은 backend+frontend 가 함께 있는 폴더를 몸의 뿌리로 본다
    handler = _load_handler()
    monkeypatch.setattr(handler, '_REPO_ROOT', repo)
    monkeypatch.setattr(handler, '_red_grant_active', lambda: None)
    monkeypatch.setattr('model_resolver.get_base_path', lambda: repo)
    for name in ('get_base_path', 'get_source_root', 'get_code_root'):
        monkeypatch.setattr('runtime_utils.' + name, lambda: repo)

    def call(name, args):
        result = handler.execute(args, ToolContext(str(repo), name, agent_id='agent_001'))
        if isinstance(result, dict) or name in {'read_file', 'edit_file'}:
            return result
        try:
            return json.loads(result)
        except ValueError:  # 관문 거절은 평문 'Error: …' 로 온다
            return {'success': False, 'error': result}

    with actor_context(agent_id='agent_001', task_id='task-ordinary', origin='user'), request_scope(repo, 'agent_001'):
        token = execution_turn._current.set(execution_turn.Binding(None, 'agent_001', 'task-ordinary'))
        try:
            yield repo, handler, call, workspace()
        finally:
            execution_turn._current.reset(token)


def test_turn_scratch_lives_inside_the_body_and_the_gate_sees_it(ordinary_turn):
    repo, handler, call, work = ordinary_turn
    assert work.is_relative_to(repo / 'data/script_runs/transient'), work
    # 관문이 이 저장소를 몸으로 알아본다 — 못 알아보면 아래 시험들이 관문을 지나지 않고 통과한다.
    refused = handler._red_zone_violation(str(repo / 'data/script_runs/registry.json'))
    assert refused and refused.startswith('Error'), refused


def test_ordinary_turn_writes_reads_and_edits_its_scratch(ordinary_turn):
    repo, handler, call, work = ordinary_turn
    made = call('write_file', {'path': '~turn/tp1.json', 'content': '{"n": 1}'})
    assert made['success'], made
    assert (work / 'tp1.json').read_text() == '{"n": 1}'
    assert call('read_file', {'path': '~turn/tp1.json'}) == '{"n": 1}'
    edit = call('edit_file', {'path': '~turn/tp1.json', 'old_string': '1', 'new_string': '2'})
    assert 'Error' not in str(edit)[:40], edit
    assert (work / 'tp1.json').read_text() == '{"n": 2}'
    for name, args in [
        ('make_directory', {'path': '~turn/sub'}),
        ('copy_path', {'src': '~turn/tp1.json', 'dest': '~turn/sub/b.json'}),
        ('move_path', {'src': '~turn/sub/b.json', 'dest': '~turn/sub/c.json'}),
        ('delete_path', {'path': '~turn/sub/c.json'}),
    ]:
        result = call(name, args)
        assert result.get('success', True) and not result.get('error'), (name, result)
    assert not (work / 'sub/c.json').exists()


def test_gate_still_refuses_receipts_and_other_turns(ordinary_turn):
    """예외는 이 턴의 work 폴더뿐이다 — 옆의 실행 영수증과 다른 턴의 작업 폴더는 그대로 거절."""
    repo, handler, call, work = ordinary_turn
    assert handler._red_zone_violation(str(work / 'a.json')) is None
    receipt = work.parent / 'receipt.json'
    other = work.parent.parent / ('f' * 64) / 'work' / 'a.json'
    for path in (receipt, other, repo / 'data/script_runs/registry.json'):
        refused = handler._red_zone_violation(str(path))
        assert refused and refused.startswith('Error'), (path, refused)
    denied = call('write_file', {'path': str(receipt), 'content': 'x'})
    assert not denied['success'] and not receipt.exists(), denied


@pytest.mark.parametrize('restriction', ['nodes', 'nonowner'])
def test_gate_refuses_scratch_when_turn_may_not_run_local_code(ordinary_turn, monkeypatch, restriction):
    """노드가 제한된 문맥과 주인이 아닌 주체는 ~turn 자체를 쓸 수 없다 — 관문 예외가 그 권한을 넓히지 않는다."""
    import principal
    from contextlib import nullcontext
    repo, handler, call, work = ordinary_turn
    if restriction == 'nodes':
        monkeypatch.setattr('thread_context.get_allowed_nodes', lambda: ['self'])
    with principal.narrow(principal.ANONYMOUS) if restriction == 'nonowner' else nullcontext():
        for path in ('~turn/no.py', str(work / 'no.py')):
            result = call('write_file', {'path': path, 'content': 'FORBIDDEN'})
            assert not result['success'], (path, result)
    assert not (work / 'no.py').exists()
