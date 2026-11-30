"""가이드 후처리가 예약된 수리의 입력 판본을 바꾸지 않는지 확인한다."""
import json
import pytest
import boot_paths  # noqa: F401
import guide_feedback as feedback
from restart_protocol import atomic_json


@pytest.mark.parametrize('status,pending', [('apply_scheduled', True), ('applying', True),
                                          ('staging', False), ('applied', False)])
def test_feedback_preserves_reserved_inputs_and_full_proposal(tmp_path, monkeypatch, status, pending):
    guides = tmp_path / 'guides'
    guides.mkdir()
    path = guides / 'test.md'
    path.write_text('원래 가이드\n')
    proposal = tmp_path / 'proposals.jsonl'
    monkeypatch.setattr(feedback, 'GUIDES_DIR', guides)
    monkeypatch.setattr(feedback, 'PROPOSALS_PATH', proposal)
    monkeypatch.setattr('repair_continuation.state_root', lambda: tmp_path)
    atomic_json(tmp_path / 'repair_sessions/task.json', {'status': status})
    observation = '보존할 관측 ' * 100
    out = {'observations': [observation]}
    monkeypatch.setattr(feedback, '_live_actions', lambda: set())
    monkeypatch.setattr(feedback, 'should_review', lambda *a: (True, 'test'))
    monkeypatch.setattr(feedback, '_review_one', lambda *a: out)
    monkeypatch.setattr(feedback, '_record_edit', lambda *a: None)
    monkeypatch.setattr('guide_registry.record_review', lambda *a: None)
    result = feedback.review_used_guides(['test.md'], 'request', 'answer')
    if pending:
        assert path.read_text() == '원래 가이드\n'
        assert result['appended'] == 0 and result['proposed'] == 1
        assert json.loads(proposal.read_text())['feedback'] == out
    else:
        assert observation.strip() in path.read_text() and result['appended'] == 1


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


def test_driver_feedback_preserves_full_evidence_and_source_hash_without_append(tmp_path, monkeypatch):
    import hashlib
    guides = tmp_path / 'guides'
    guides.mkdir()
    path = guides / 'driver.md'
    path.write_text('## Call\nOriginal contract\n')
    proposal = tmp_path / 'proposals.jsonl'
    monkeypatch.setattr(feedback, 'GUIDES_DIR', guides)
    monkeypatch.setattr(feedback, 'PROPOSALS_PATH', proposal)
    monkeypatch.setattr('guide_registry.guide_delivery', lambda _: {'driver_owned': True})
    monkeypatch.setattr(feedback, '_live_actions', lambda: set())
    monkeypatch.setattr(feedback, 'should_review', lambda *a: (True, 'test'))
    monkeypatch.setattr('guide_registry.record_review', lambda *a: None)
    out = {'observations': ['A device failed; unknown installed version'],
           'factual_fixes': [{'old': 'Original', 'new': 'Unfounded'}]}
    monkeypatch.setattr(feedback, '_review_one', lambda *a: out)
    source = path.read_bytes()
    calls = [{'name': 'execute_ibl', 'result': {'device_id': 'one', 'unknown': True}}]
    result = feedback.review_used_guides(['driver.md'], 'request', 'answer', calls)
    saved = json.loads(proposal.read_text())['feedback']
    assert path.read_bytes() == source
    assert saved['review'] == out and saved['tool_calls'] == calls
    assert saved['source_hash'] == hashlib.sha256(source).hexdigest()
    assert result['appended'] == result['fixed'] == 0 and result['proposed'] == 1


def test_guides_with_a_memory_tree_do_not_grow_by_observation(tmp_path, monkeypatch):
    """기억이 딸린 가이드의 실측은 본문에 쌓지 않는다 — 사실의 자리는 기억 트리의 낱장이다(2026-11-30).

    실측: 2026-11-29 에 얇은 뿌리로 고친 money_report.md 에 턴 뒤 검토가 실측 두 줄을 다시 덧붙였다.
    기억이 없는 가이드는 전처럼 '실측 기록' 절에 쌓인다.
    """
    guides = tmp_path / 'guides'
    guides.mkdir()
    for name in ('thin.md', 'plain.md'):
        (guides / name).write_text('원래 가이드\n')
    proposal = tmp_path / 'proposals.jsonl'
    monkeypatch.setattr(feedback, 'GUIDES_DIR', guides)
    monkeypatch.setattr(feedback, 'PROPOSALS_PATH', proposal)
    monkeypatch.setattr('repair_continuation.state_root', lambda: tmp_path)
    monkeypatch.setattr('guide_registry.guide_delivery', lambda _: {'mode': 'full'})
    monkeypatch.setattr('guide_registry.guide_memory', lambda name: '일감찾기' if name == 'thin.md' else '')
    monkeypatch.setattr(feedback, '_live_actions', lambda: set())
    monkeypatch.setattr(feedback, 'should_review', lambda *a: (True, 'test'))
    monkeypatch.setattr(feedback, '_review_one', lambda *a: {'observations': ['그 사이트는 로그인 없이 읽힌다']})
    monkeypatch.setattr(feedback, '_record_edit', lambda *a: None)
    monkeypatch.setattr('guide_registry.record_review', lambda *a: None)
    result = feedback.review_used_guides(['thin.md', 'plain.md'], 'request', 'answer')
    assert (guides / 'thin.md').read_text() == '원래 가이드\n'                       # 본문은 그대로
    assert '로그인 없이 읽힌다' in (guides / 'plain.md').read_text()                 # 기억이 없는 가이드는 전처럼
    assert result['appended'] == 1 and result['proposed'] == 1 and 'observed' not in result
    saved = json.loads(proposal.read_text())
    assert saved['feedback'] == {'observations': ['그 사이트는 로그인 없이 읽힌다'], 'memory': '일감찾기'}
