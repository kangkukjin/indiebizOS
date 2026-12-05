"""낭비 관문: 원문/의존성 보존, 판본별 귀속, 원장 및 수리 큐 재배달."""
import json

import boot_paths  # noqa: F401
import pytest

from test_unified_distill_2026_09_21 import env, arm, empty  # noqa: F401


@pytest.mark.parametrize('message', [
    'AI 팁보고서를 쓰는 관용구를 다시 만들어봐.', '그럼 가이드를 잘 읽고 갱신해봐.',
    'Indiebizos 홈페이지를 개선해봐.', '그럼 그렇게 고쳐봐.', '이 결과를 다시 확인해 보세요.',
    '전체 시스템을 살펴봐.', '색상을 바꿔봐.',
])
def test_commands_reach_existing_semantic_distiller(monkeypatch, message):
    from types import SimpleNamespace
    import distill_memory_adapters as adapters
    db = SimpleNamespace(search=lambda *a, **kw: [], _get_db_path=lambda *a: "fixture")
    monkeypatch.setattr(adapters, 'memory_modules', lambda: (db, SimpleNamespace(map_text=lambda *a: "")))
    section = adapters.prepare_deep({'user_message': message, 'project_path': '.', 'agent_id': 'fixture'})
    assert section['eligible'] and section['utterance'] == message
    assert section['allowed_ids'] == [1]


def test_mixed_request_keeps_independent_fact():
    from memory_evidence import durable_source_units
    units = durable_source_units('나는 존댓말을 선호해. 홈페이지를 개선해봐.')
    assert [u['text'] for u in units if u['eligible']] == ['나는 존댓말을 선호해.', '홈페이지를 개선해봐.']
    assert durable_source_units('나는 시스템을 고쳐봐야겠다고 생각한다.')[0]['eligible']


def repair_env(monkeypatch):
    import repair_verdict_distill as rv
    import forage_memory as fm
    meta, asked = {rv._META_KEY: 'anchor'}, []
    commits = ['old', 'middle', 'recent', 'newest']
    monkeypatch.setattr(fm, 'get_meta', lambda key: meta.get(key))
    monkeypatch.setattr(fm, 'set_meta', lambda key, val: meta.__setitem__(key, val))
    monkeypatch.setattr(rv, '_repo_root', lambda: '/fixture/repo')
    monkeypatch.setattr(rv, '_pending_commits', lambda root, last: commits[commits.index(last)+1:] if last in commits else commits)
    monkeypatch.setattr(rv, '_commit_detail', lambda *a: ('fix problem', ['backend/file.py']))
    monkeypatch.setattr(rv, '_known_map_text', lambda *a: '')
    monkeypatch.setattr(rv, '_distill_commit', lambda body, repo, h, *a: asked.append(h) or 0)
    return rv, meta, asked


def test_repair_recent_first_preserves_backlog_and_completed_holes(monkeypatch):
    rv, meta, asked = repair_env(monkeypatch)
    first = rv.run_repair_verdict_distill(limit=2)
    assert asked == ['newest', 'old'] and first['remaining'] == 2
    assert meta[rv._META_KEY] == 'old'
    assert json.loads(meta[rv._DONE_KEY]) == ['newest']
    second = rv.run_repair_verdict_distill(limit=2)
    assert asked == ['newest', 'old', 'recent', 'middle']
    assert second['remaining'] == 0 and meta[rv._META_KEY] == 'newest'
    assert rv.run_repair_verdict_distill(limit=2)['scanned'] == 0


def test_repair_failure_is_not_completion_and_no_cues_do_not_consume_model_budget(monkeypatch):
    rv, meta, asked = repair_env(monkeypatch)
    monkeypatch.setattr(rv, '_distill_commit', lambda *a: None)
    assert rv.run_repair_verdict_distill(limit=2)['remaining'] == 4
    assert meta[rv._META_KEY] == 'anchor'
    monkeypatch.setattr(rv, '_commit_detail', lambda *a: ('docs: text', []))
    assert rv.run_repair_verdict_distill(limit=1)['remaining'] == 0
    assert asked == [] and meta[rv._META_KEY] == 'newest'


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
